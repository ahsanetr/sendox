"use client";

import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  ArrowRight,
  ChevronLeft,
  ChevronRight,
  Users,
  CircleAlert,
  CircleCheck,
  Clock,
  Eye,
  ListFilter,
  type LucideIcon,
  MessageSquare,
  Palette,
  Plus,
  ExternalLink,
  FileSearch,
  Info,
  LayoutTemplate,
  Mail,
  Monitor,
  ShieldAlert,
  Send as SendIcon,
  Smartphone,
  Sparkles,
  Square,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";

import {
  type EmailLayoutInfo,
  type EmailRenderDetail,
  type MessageDetail,
  type MessageList,
  type MessageSummary,
  type PromptRecord,
  type EngagementDetail,
  type SendRunDetail,
  type DesignReview,
  type ValidationDetail,
  type DesignPlan,
  type ValidationFinding,
  approveMessage,
  controlSendRun,
  getSendRun,
  getMessage,
  getMessagePrompt,
  getMessages,
  getRender,
  getReview,
  getValidation,
  rejectMessage,
  buildMessage,
  waitForJob,
  renderViewUrl,
  startSendRun,
  validateMessage,
  answerClaim,
  writeMessage,
  type OfferAnswer,
  type OfferQuestion,
} from "@/lib/api";
import { useDeveloperView, useSession } from "@/lib/session";

import {
  AgentProgress,
  BUILDING,
  WRITING,
  type Outcome,
} from "./agent-progress";
import { usePolledResource } from "@/lib/use-polled-resource";
import { Button, EmptyState, Pill } from "@/components/app/primitives";
import { Reveal } from "@/components/app/reveal";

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
 *
 *  The centre column has two tabs because there are two different review
 *  questions and they want different renderings. "Copy" is for the words, laid
 *  out for reading; "Email" is the compiled HTML in an iframe at a real
 *  viewport width, which is the only way to answer whether the design works
 *  (M11 FE-7). Showing one and calling it both is how a line break that only
 *  breaks on a phone reaches an inbox.
 */
/** What a person can do from the checks panel. `confirm` and `remove` answer
 *  one "please confirm", and carry the claim in the second argument. */
type Decision = "check" | "approve" | "reject" | "confirm" | "remove";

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
  // Home hands a brief over in the address, so what was typed there is waiting
  // in the box here. This screen only mounts in the browser, after sign-in.
  const [goal, setGoal] = useState(() =>
    typeof window === "undefined"
      ? ""
      : (new URLSearchParams(window.location.search).get("goal") ?? ""),
  );
  const goalInput = useRef<HTMLInputElement>(null);
  const [channel, setChannel] = useState<Channel>("all");
  const [filter, setFilter] = useState<Filter>("all");
  const [sort, setSort] = useState<Sort>("newest");
  // The question the API asks before writing a sale email with no figure in
  // it, and what the merchant typed in answer. Held here rather than in the
  // brief so the brief stays exactly what they wrote.
  const [question, setQuestion] = useState<OfferQuestion | null>(null);
  const [discount, setDiscount] = useState("");
  const [busy, setBusy] = useState(false);
  // Kept after the request finishes: the outcome is the part worth
  // reading, and a panel that vanishes on completion makes a failure look
  // like nothing having happened.
  const [writeOutcome, setWriteOutcome] = useState<Outcome | null>(null);
  const [buildOutcome, setBuildOutcome] = useState<Outcome | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [subjectIndex, setSubjectIndex] = useState(0);
  const [render, setRender] = useState<EmailRenderDetail | null>(null);
  const [rendering, setRendering] = useState(false);
  const [tab, setTab] = useState<DetailTab>("overview");
  const [validation, setValidation] = useState<ValidationDetail | null>(null);
  const [review, setReview] = useState<DesignReview | null>(null);
  const [checking, setChecking] = useState(false);
  // The draft whose background work is being followed, if any.
  const following = useRef<string | null>(null);
  const [run, setRun] = useState<SendRunDetail | null>(null);
  const [engagement, setEngagement] = useState<EngagementDetail | null>(null);
  const [sending, setSending] = useState(false);

  async function open(messageId: string) {
    if (!workspaceId) return;
    // Whatever was being followed belongs to the draft being left.
    following.current = null;
    setShowPrompt(false);
    setPrompt(null);
    setSubjectIndex(0);
    setRender(null);
    setValidation(null);
    setReview(null);
    setEngagement(null);
    setRun(null);
    // The progress box is about the draft that was built, not this one.
    setBuildOutcome(null);
    setWriteOutcome(null);
    setTab("overview");
    setSelected(await getMessage(workspaceId, messageId));
    window.scrollTo({ top: 0 });
    // Separately, and after: a draft that has never been rendered or checked
    // is the normal case, and the copy should not wait on finding that out.
    const [built, checked, dispatched, looked] = await Promise.all([
      getRender(workspaceId, messageId),
      getValidation(workspaceId, messageId),
      getSendRun(workspaceId, messageId),
      getReview(workspaceId, messageId),
    ]);
    setRender(built.render);
    setValidation(checked.validation);
    setRun(dispatched.run);
    setEngagement(dispatched.engagement);
    setReview(looked);
  }

  /** Start a dispatch, or control one that is running.
   *
   *  While a run is in flight the detail is re-fetched on a short timer. A
   *  send at one message a second is slow enough that a static screen looks
   *  broken, and the run's own counters are the only honest progress bar —
   *  anything smoother would be an animation pretending to know more than
   *  the server has said.
   */
  async function dispatch(action: "start" | "pause" | "resume" | "stop") {
    if (!workspaceId || !selected) return;
    setSending(true);
    setError(null);
    try {
      const next =
        action === "start"
          ? await startSendRun(workspaceId, selected.id)
          : await controlSendRun(workspaceId, run!.id, action);
      setRun(next);
      if (action !== "stop") void followRun();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setSending(false);
    }
  }

  async function followRun() {
    if (!workspaceId || !selected) return;
    for (let i = 0; i < 200; i += 1) {
      await new Promise((resolve) => setTimeout(resolve, 1500));
      const detail = await getSendRun(workspaceId, selected.id);
      const latest = detail.run;
      setRun(latest);
      setEngagement(detail.engagement);
      if (
        !latest ||
        ["sent", "failed", "stopped", "paused"].includes(latest.status)
      )
        return;
    }
  }

  /** Run every check, or record a human decision about what they found. */
  async function decide(action: Decision, note = "") {
    if (!workspaceId || !selected) return;
    setChecking(true);
    setError(null);
    try {
      // For `confirm` and `remove`, `note` carries the claim being answered.
      const call =
        action === "check"
          ? validateMessage(workspaceId, selected.id)
          : action === "approve"
            ? approveMessage(workspaceId, selected.id, note)
            : action === "reject"
              ? rejectMessage(workspaceId, selected.id, note)
              : answerClaim(workspaceId, selected.id, action, note);
      setValidation(await call);
      if (action === "confirm" || action === "remove") {
        // Removing a sentence rebuilds the email, and either answer moves
        // the build onto the new result — so the preview is stale too.
        setRender((await getRender(workspaceId, selected.id)).render);
      }
      // The status lives on the message and the list shows it, so the list is
      // now stale in a way a person would notice.
      setSelected(await getMessage(workspaceId, selected.id));
      refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setChecking(false);
    }
  }

  /** Keep a freshly built email current while the work behind it finishes.
   *
   *  A build is shown the moment it exists. After that the claim checks land
   *  (about a minute), and the design review may look at the email and
   *  improve it (a few minutes) — the same draft, updated in place. Without
   *  this the merchant would be looking at the first version until they
   *  reloaded the page.
   *
   *  Stops when the checks are in and two looks in a row find nothing new,
   *  when another draft is opened, or after eight minutes.
   */
  async function follow(messageId: string) {
    if (!workspaceId) return;
    following.current = messageId;
    let seen = "";
    let quiet = 0;
    let named = false;
    for (let tick = 0; tick < 48 && following.current === messageId; tick += 1) {
      await new Promise((resolve) => setTimeout(resolve, 10_000));
      if (following.current !== messageId) return;
      try {
        const [built, checked, looked] = await Promise.all([
          getRender(workspaceId, messageId),
          getValidation(workspaceId, messageId),
          getReview(workspaceId, messageId),
        ]);
        if (following.current !== messageId) return;
        setRender(built.render);
        setValidation(checked.validation);
        setReview(looked);
        if (!named && built.render) {
          // The subject lines are written by the build. A draft opened
          // before it finished is still showing none.
          const current = await getMessage(workspaceId, messageId);
          if (following.current !== messageId) return;
          if (current.subject_variants.length > 0) {
            named = true;
            setSelected(current);
            refresh();
          }
        }
        const now = [
          built.render?.html_bytes,
          built.render?.validation_id,
          checked.validation?.id,
          looked?.rounds.length,
        ].join("|");
        quiet = now === seen ? quiet + 1 : 0;
        seen = now;
        const checkedThisBuild =
          !!checked.validation && built.render?.validation_id === checked.validation.id;
        if (checkedThisBuild && (looked?.rounds.length ?? 0) > 0 && quiet >= 6) return;
      } catch {
        // A dropped poll is not worth an error on screen; the next one tries again.
      }
    }
  }

  /** Build the email. `layout` set means the merchant overrode the agent. */
  async function build(layout?: string, draft?: MessageDetail) {
    // `draft` is a brief saved a moment ago: state has not caught up with it.
    const target = draft ?? selected;
    if (!workspaceId || !target) return;
    setRendering(true);
    setError(null);
    setBuildOutcome({ status: "running" });
    // A new build replaces the last one's review and checks; showing them
    // beside an email that is being rebuilt says they are about it.
    setReview(null);
    setValidation(null);
    try {
      // Through the job, not the synchronous render. The composer takes two
      // to seven minutes, and Railway's proxy cuts a request held open that
      // long — the connection dies with no response headers, so the browser
      // reported it as a CORS failure on an endpoint whose CORS is fine.
      //
      // The request key is derived from the message and the chosen layout, so
      // a double-click or a retry after a dropped connection joins the
      // existing job instead of starting a second seven-minute model call.
      const job = await buildMessage(workspaceId, target.id, {
        layout,
        requestKey: `build:${target.id}:${layout ?? "agent"}`,
      });
      const finished = await waitForJob(workspaceId, job.id);
      if (finished.state !== "done") {
        throw new Error(finished.error ?? "The build did not finish.");
      }

      // The job carries ids, not the render, so it is fetched once at the end.
      const { render: result } = await getRender(workspaceId, target.id);
      if (!result) throw new Error("The build finished but produced no email.");
      const built = result;
      const sections = built.design_plan?.sections?.length ?? 0;
      setBuildOutcome({
        status: "done",
        // What was made, for the person who asked. How big it is and which
        // layout it used are on the preview, for operators.
        summary: sections
          ? `Your email is ready — ${sections} sections, designed for this message.`
          : "Your email is ready.",
      });
      setRender(built);
      // The build wrote the subject lines and preheader too.
      setSelected(await getMessage(workspaceId, target.id));
      // The list names a draft by its subject, which exists only now.
      refresh();
      setTab("email");
      // The email is on screen now; the checks and the design review are
      // still running behind it and will change what is shown.
      void follow(target.id);
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : String(cause);
      setBuildOutcome({ status: "failed", error: message });
      setError(null);
    } finally {
      setRendering(false);
    }
  }

  async function write(answer: OfferAnswer = {}) {
    if (!workspaceId || goal.trim().length < 3) return;
    setBusy(true);
    setError(null);
    setWriteOutcome({ status: "running" });
    try {
      const outcome = await writeMessage(workspaceId, goal.trim(), [], answer);
      if (outcome.kind === "question") {
        // Nothing was written and nothing was spent. The brief stays in the
        // box, because the answer is about to become part of it.
        setQuestion(outcome.question);
        setWriteOutcome(null);
        return;
      }
      setQuestion(null);
      setDiscount("");
      const draft = outcome.draft;
      const written = draft.subject_variants.length > 0;
      setWriteOutcome({
        status: "done",
        summary: written
          ? `Draft written — ${draft.subject_variants.length} subject lines to choose from.`
          : "Brief saved. The subject lines and the email are being written together.",
      });
      // Everything on screen belongs to the draft being left: its email, its
      // checks, its design review, its build's progress.
      following.current = null;
      setSelected(draft);
      setSubjectIndex(0);
      setRender(null);
      setValidation(null);
      setReview(null);
      setEngagement(null);
      setBuildOutcome(null);
      setRun(null);
      // A brief with no words yet opens on the email being built.
      setTab(written ? "overview" : "email");
      setGoal("");
      refresh();
      // One pass writes the envelope and the email, so there is nothing to
      // read until it is built.
      if (!written) void build(undefined, draft);
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : String(cause);
      setWriteOutcome({ status: "failed", error: message });
      setError(null); // the panel carries it, so it is not said twice
    } finally {
      setBusy(false);
    }
  }

  async function openPrompt() {
    if (!workspaceId || !selected) return;
    setShowPrompt(true);
    if (!prompt) setPrompt(await getMessagePrompt(workspaceId, selected.id));
  }

  // A link from Home names the message to open. Deferred a tick, so the
  // effect itself only schedules.
  const openRef = useRef(open);
  useEffect(() => {
    openRef.current = open;
  });
  useEffect(() => {
    if (!workspaceId) return;
    const wanted = new URLSearchParams(window.location.search).get("open");
    if (!wanted) return;
    const timer = window.setTimeout(() => void openRef.current(wanted), 0);
    return () => window.clearTimeout(timer);
  }, [workspaceId]);

  if (!activeWorkspace) {
    return (
      <EmptyState
        icon={Mail}
        headline="Select a workspace"
        body="Messages belong to one brand. Choose a workspace from the switcher."
      />
    );
  }

  const all = list?.messages ?? [];
  const inChannel = channel === "all" ? all : all.filter((m) => m.channel === channel);
  const counts: Record<Filter, number> = {
    all: inChannel.length,
    needs_review: inChannel.filter((m) => stateOf(m) === "needs_review").length,
    approved: inChannel.filter((m) => stateOf(m) === "approved").length,
    sent: inChannel.filter((m) => stateOf(m) === "sent" || stateOf(m) === "sending").length,
    draft: inChannel.filter((m) => stateOf(m) === "draft").length,
  };
  const shown = inChannel
    .filter((m) =>
      filter === "all"
        ? true
        : filter === "sent"
          ? stateOf(m) === "sent" || stateOf(m) === "sending"
          : stateOf(m) === filter,
    )
    .sort((one, two) => {
      if (sort === "confidence") {
        // Least sure first: those are the ones that need a person.
        return (one.checks?.confidence ?? 2) - (two.checks?.confidence ?? 2);
      }
      const order = (one.created_at ?? "").localeCompare(two.created_at ?? "");
      return sort === "oldest" ? order : -order;
    });

  if (selected) {
    const position = shown.findIndex((m) => m.id === selected.id);
    return (
      <Detail
        message={selected}
        summary={all.find((m) => m.id === selected.id) ?? null}
        audience={list?.audience ?? 0}
        position={position}
        total={shown.length}
        onStep={(by) => {
          const next = shown[position + by];
          if (next) void open(next.id);
        }}
        onBack={() => setSelected(null)}
        tab={tab}
        onTab={(next) => {
          setTab(next);
          if (next === "prompt") void openPrompt();
        }}
        subjectIndex={subjectIndex}
        onPickSubject={setSubjectIndex}
        prompt={showPrompt ? prompt : null}
        render={render}
        rendering={rendering}
        buildOutcome={buildOutcome}
        layouts={list?.layouts ?? []}
        onBuild={(layout) => void build(layout)}
        validation={validation}
        checking={checking}
        onDecide={(action, note) => void decide(action, note)}
        run={run}
        engagement={engagement}
        sending={sending}
        onDispatch={(action) => void dispatch(action)}
        review={review}
        error={error}
      />
    );
  }

  return (
    <div className="flex flex-col gap-6 px-4 sm:px-8 pt-7 pb-10">
      <header className="flex flex-wrap items-center gap-4">
        <div className="min-w-0 flex flex-col gap-1">
          <h1 className="text-[1.8125rem] font-bold tracking-[-0.03em]">Messages</h1>
        </div>
        <div className="ml-auto flex flex-wrap items-center gap-3">
          <div
            role="tablist"
            aria-label="Channel"
            className="flex items-center gap-0.5 rounded-full bg-surface-sunken p-1"
          >
            {CHANNELS.map(({ id, label, icon: Icon }) => (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={channel === id}
                onClick={() => setChannel(id)}
                className={`flex h-8 cursor-pointer items-center gap-1.5 rounded-full px-3.5 text-[0.8125rem] transition-colors duration-200 ${
                  channel === id
                    ? "bg-card font-semibold text-foreground shadow-sm"
                    : "font-medium text-muted-foreground hover:text-foreground"
                }`}
              >
                {Icon && <Icon className="size-3.5" aria-hidden />}
                {label}
              </button>
            ))}
          </div>
          <button
            type="button"
            onClick={() => goalInput.current?.focus()}
            className="flex h-10 cursor-pointer items-center gap-2 rounded-full bg-primary px-5 font-semibold text-primary-foreground shadow-sm transition-colors duration-200 hover:bg-primary-strong active:bg-primary-deep"
          >
            <Plus className="size-4" aria-hidden strokeWidth={2.5} />
            New message
          </button>
        </div>
      </header>

      {/* The one thing this screen is for, given the room the design gives
          it: say what to send, and see what happens to it on the way. */}
      <Reveal>
      <section
        aria-label="Write a new message"
        className="rounded-3xl border border-primary/25 p-6 sm:p-8"
        style={{
          background:
            "linear-gradient(110deg, var(--primary-soft) 0%, var(--primary-wash) 55%, var(--accent) 100%)",
        }}
      >
        <div>
          <div className="min-w-0 max-w-[50rem]">
            {list?.ready === false && (
              <p className="mb-3 flex items-center gap-2 text-xs font-semibold text-attention-soft-foreground">
                <span aria-hidden className="size-1.5 rounded-full bg-attention" />
                The AI writer is not set up on this server yet
              </p>
            )}
            <h2 className="text-[1.4375rem] leading-tight font-bold tracking-[-0.025em] text-balance">
              What should we send next?
            </h2>
            <p className="mt-2 max-w-[44rem] leading-relaxed text-pretty text-subtle-foreground">
              Describe in one line the email you want to send.
            </p>

            <div className="mt-5 flex items-center gap-2 rounded-full bg-card py-1.5 pr-1.5 pl-5 shadow-sm ring-1 ring-border focus-within:ring-2 focus-within:ring-ring/60">
              <Sparkles className="size-4 shrink-0 text-primary-deep" aria-hidden />
              <label htmlFor="message-goal" className="sr-only">
                What should this message do?
              </label>
              <input
                id="message-goal"
                ref={goalInput}
                value={goal}
                onChange={(event) => setGoal(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") void write();
                }}
                disabled={busy || list?.ready === false}
                placeholder="First cold snap — write to people who have never bought from us"
                className="h-10 min-w-0 flex-1 bg-transparent outline-none placeholder:text-muted-foreground/80 disabled:opacity-50"
              />
              <button
                type="button"
                onClick={() => void write()}
                disabled={busy || goal.trim().length < 3}
                className="h-10 shrink-0 cursor-pointer rounded-full bg-primary px-5 font-semibold text-primary-foreground transition-colors duration-200 hover:bg-primary-strong active:bg-primary-deep disabled:cursor-not-allowed disabled:opacity-50"
              >
                {busy ? "Writing…" : "Write a draft"}
              </button>
            </div>

            <div className="mt-3.5 flex flex-wrap items-center gap-2 text-[0.8125rem]">
              <span className="text-muted-foreground">Try:</span>
              {SUGGESTIONS.map((idea) => (
                <button
                  key={idea}
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    setGoal(idea);
                    goalInput.current?.focus();
                  }}
                  className="cursor-pointer rounded-full border border-border bg-card px-3 py-1 font-medium text-subtle-foreground transition-colors duration-200 hover:border-border-strong hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {idea}
                </button>
              ))}
            </div>

            {question && (
          <div className="mt-3 rounded-lg bg-attention-soft px-3 py-3 text-[0.8125rem] text-attention-soft-foreground">
            <p className="font-medium">{question.ask}</p>
            <p className="mt-1 opacity-90">{question.why}</p>
            <div className="mt-2.5 flex flex-wrap items-center gap-2">
              <input
                aria-label={question.ask}
                value={discount}
                onChange={(event) => setDiscount(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && discount.trim())
                    void write({ discount: discount.trim() });
                }}
                placeholder="25%, or 200 kr off, or 3 for 2"
                className="h-9 min-w-48 flex-1 rounded-lg border border-input bg-card px-3 text-foreground outline-none transition placeholder:text-muted-foreground/70 focus:border-ring focus:ring-2 focus:ring-ring/25"
              />
              <Button
                onClick={() => void write({ discount: discount.trim() })}
                disabled={busy || !discount.trim()}
              >
                Use this
              </Button>
              <Button
                variant="quiet"
                onClick={() => void write({ withoutFigures: true })}
                disabled={busy}
              >
                Write without figures
              </Button>
            </div>
          </div>
            )}
            {writeOutcome && <AgentProgress stages={WRITING} outcome={writeOutcome} />}
            {error && (
              <p className="mt-3 rounded-lg bg-destructive-soft px-3 py-2 text-[0.8125rem] text-destructive-soft-foreground">
                {error}
              </p>
            )}
          </div>

        </div>
      </section>
      </Reveal>

      <Reveal delay={80} className="flex flex-wrap items-center gap-2">
        <div role="tablist" aria-label="Show" className="flex flex-wrap items-center gap-2">
          {FILTERS.map(({ id, label }) => {
            const active = filter === id;
            return (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setFilter(id)}
                className={`flex h-9 cursor-pointer items-center gap-2 rounded-full px-4 text-[0.8125rem] font-medium transition-colors duration-200 ${
                  active
                    ? "bg-brand-deep text-brand-deep-foreground"
                    : "border border-border bg-card text-subtle-foreground hover:border-border-strong hover:text-foreground"
                }`}
              >
                {label}
                <span
                  className={`tabular grid h-5 min-w-5 place-items-center rounded-full px-1.5 text-xs font-semibold ${
                    active ? "bg-primary text-primary-foreground" : "bg-surface-sunken text-subtle-foreground"
                  }`}
                >
                  {counts[id]}
                </span>
              </button>
            );
          })}
        </div>
        <label className="ml-auto flex h-9 items-center gap-2 rounded-full border border-border bg-card pr-2 pl-3.5 text-[0.8125rem] font-medium text-subtle-foreground">
          <ListFilter className="size-3.5" aria-hidden />
          <span className="sr-only">Order</span>
          <select
            value={sort}
            onChange={(event) => setSort(event.target.value as Sort)}
            className="cursor-pointer bg-transparent pr-1 outline-none"
          >
            <option value="newest">Newest first</option>
            <option value="oldest">Oldest first</option>
            <option value="confidence">Least sure first</option>
          </select>
        </label>
      </Reveal>

      <section aria-label="Messages" className="flex flex-col gap-2.5">
        <div
          aria-hidden
          className={`hidden px-5 text-[0.6875rem] font-semibold tracking-[0.06em] text-muted-foreground uppercase xl:grid ${COLUMNS}`}
        >
          <span>Message</span>
          <span>Status</span>
          <span>Checks</span>
          <span>Confidence</span>
          <span className="text-right">Audience</span>
          <span className="text-right">Opens</span>
          <span className="text-right">Clicks</span>
          <span />
        </div>

        {shown.length === 0 ? (
          <div className="panel">
            <EmptyState
              icon={Mail}
              headline={all.length === 0 ? "Nothing written yet" : "Nothing here"}
              body={
                all.length === 0
                  ? "Describe a message above and Sendox writes the first draft."
                  : "No messages match this view. Choose another one above."
              }
            />
          </div>
        ) : (
          shown.map((message, index) => (
            // Each row a beat after the one above, up to a point: a long
            // list should not still be arriving a second later.
            <Reveal key={message.id} delay={Math.min(index, 6) * 50}>
              <MessageRow
                message={message}
                audience={list?.audience ?? 0}
                onOpen={() => void open(message.id)}
              />
            </Reveal>
          ))
        )}
      </section>
    </div>
  );
}

// ------------------------------------------------------------- the list

type Channel = "all" | MessageSummary["channel"];
type Filter = "all" | "needs_review" | "approved" | "sent" | "draft";
type Sort = "newest" | "oldest" | "confidence";
type DetailTab =
  | "overview"
  | "copy"
  | "email"
  | "checks"
  | "subjects"
  | "layout"
  | "send"
  | "prompt";

const CHANNELS: { id: Channel; label: string; icon?: LucideIcon }[] = [
  { id: "all", label: "All" },
  { id: "email", label: "Email", icon: Mail },
  { id: "sms", label: "SMS", icon: MessageSquare },
  { id: "whatsapp", label: "WhatsApp", icon: MessageSquare },
];

// The states a message can really be in. The design also draws "Scheduled";
// nothing can be scheduled yet, and a tab that is always empty is a promise.
const FILTERS: { id: Filter; label: string }[] = [
  { id: "all", label: "All" },
  { id: "needs_review", label: "Needs review" },
  { id: "approved", label: "Approved" },
  { id: "sent", label: "Sent" },
  { id: "draft", label: "Drafts" },
];

export const SUGGESTIONS = [
  "Holiday gift guide",
  "Welcome new subscribers",
  "Win back last winter's customers",
];

export const STEPS: { label: string; icon: LucideIcon; tint: string }[] = [
  { label: "Read your brand", icon: BookOpen, tint: "bg-primary-soft text-primary-soft-foreground" },
  { label: "Write the copy", icon: Mail, tint: "bg-teal-soft text-teal" },
  { label: "Design the email", icon: Palette, tint: "bg-authored-soft text-authored" },
  { label: "Check every fact", icon: CircleCheck, tint: "bg-positive-soft text-positive" },
  { label: "Look at it, fix it", icon: Eye, tint: "bg-attention-soft text-attention" },
];

/** One grid for the header and every row, so the columns line up. */
const COLUMNS =
  "xl:grid-cols-[minmax(0,1fr)_8.5rem_8.5rem_7rem_5rem_4.5rem_4.5rem_1.5rem] xl:items-center xl:gap-x-5";

/** Where a message has got to, as one word.
 *
 *  A send is the newest fact about a message, so it wins over the status the
 *  review left behind: an approved message that has gone out is "sent".
 */
export function stateOf(message: MessageSummary): string {
  const sent = message.send?.status;
  if (sent === "sent") return "sent";
  if (sent && sent !== "stopped" && sent !== "failed") return "sending";
  return message.status;
}

/** A subject as a reader sees it: `{first_name|there}` is "there". */
export function asRead(text: string | null): string {
  if (!text) return "(no subject)";
  return text.replace(/\{[a-z_]+\|([^}]*)\}/g, "$1").replace(/\{[a-z_]+\}/g, "").trim();
}

export function ago(iso: string | null | undefined): string {
  if (!iso) return "";
  const minutes = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000));
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  if (minutes < 60 * 24) return `${Math.round(minutes / 60)} h ago`;
  if (minutes < 60 * 48) return "yesterday";
  return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

function MessageRow({
  message,
  audience,
  onOpen,
}: {
  message: MessageSummary;
  audience: number;
  onOpen: () => void;
}) {
  const state = stateOf(message);
  const { checks, send } = message;
  const Icon = message.channel === "email" ? Mail : MessageSquare;

  const stateTone = {
    draft: "bg-surface-sunken text-subtle-foreground",
    validating: "bg-surface-sunken text-subtle-foreground",
    needs_review: "bg-attention-soft text-attention-soft-foreground",
    approved: "bg-primary-soft text-primary-soft-foreground",
    rejected: "bg-destructive-soft text-destructive-soft-foreground",
    failed: "bg-destructive-soft text-destructive-soft-foreground",
    sending: "bg-teal-soft text-teal",
    sent: "bg-positive-soft text-positive-soft-foreground",
  }[state] ?? "bg-surface-sunken text-subtle-foreground";

  const when =
    state === "sent" || state === "sending"
      ? `sent ${ago(send?.at)}`
      : `written ${ago(message.created_at ?? message.generated_at)}`;

  // Who it went to once it has gone; who it would reach before that.
  const reach = send ? send.total : audience;
  const percent = (rate: number | null | undefined) =>
    rate === null || rate === undefined ? "—" : `${(rate * 100).toFixed(1)}%`;

  return (
    <button
      type="button"
      onClick={onOpen}
      className={`lift grid w-full cursor-pointer gap-x-4 gap-y-3 rounded-2xl border border-border bg-card px-5 py-4 text-left hover:border-border-strong ${COLUMNS}`}
    >
      <span className="flex min-w-0 items-center gap-3.5">
        <span
          aria-hidden
          className="grid size-9 shrink-0 place-items-center text-foreground"
        >
          <Icon className="size-[1.375rem]" strokeWidth={1.8} />
        </span>
        <span className="min-w-0">
          <span className="block truncate font-semibold">{asRead(message.subject)}</span>
          <span className="block truncate text-xs text-muted-foreground">
            {inWords(message.channel)} · {when}
          </span>
        </span>
      </span>

      <span>
        <span className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-semibold ${stateTone}`}>
          <span aria-hidden className="size-1.5 rounded-full bg-current opacity-70" />
          {inWords(state).toLowerCase()}
        </span>
      </span>

      <CheckSummary checks={checks} />

      <span className="flex flex-col gap-1.5">
        {checks ? (
          <>
            <span className="tabular text-[0.875rem] font-semibold">
              {Math.round(checks.confidence * 100)}%
            </span>
            <span aria-hidden className="block h-1 w-20 overflow-hidden rounded-full bg-muted">
              <span
                className={`block h-full rounded-full ${
                  checks.confidence < 0.6
                    ? "bg-destructive"
                    : checks.confidence < 0.8
                      ? "bg-attention"
                      : "bg-primary"
                }`}
                style={{ width: `${Math.round(checks.confidence * 100)}%` }}
              />
            </span>
          </>
        ) : (
          <span className="text-muted-foreground">—</span>
        )}
      </span>

      <span className="tabular font-semibold xl:text-right">
        <span className="mr-1.5 text-xs font-normal text-muted-foreground xl:hidden">Audience</span>
        {reach > 0 ? reach.toLocaleString() : <span className="font-normal text-muted-foreground">—</span>}
      </span>
      <span className="tabular xl:text-right">
        <span className="mr-1.5 text-xs text-muted-foreground xl:hidden">Opens</span>
        {percent(send?.open_rate)}
      </span>
      <span className="tabular xl:text-right">
        <span className="mr-1.5 text-xs text-muted-foreground xl:hidden">Clicks</span>
        {percent(send?.click_rate)}
      </span>
      <ChevronRight aria-hidden className="hidden size-4 text-muted-foreground xl:block" />
    </button>
  );
}

function CheckSummary({ checks }: { checks: MessageSummary["checks"] }) {
  if (!checks) {
    return (
      <span className="flex items-center gap-1.5 text-[0.8125rem] font-medium text-muted-foreground">
        <Clock className="size-4" aria-hidden />
        Not checked
      </span>
    );
  }
  if (checks.blockers > 0) {
    return (
      <span className="flex items-center gap-1.5 text-[0.8125rem] font-semibold text-destructive">
        <CircleAlert className="size-4" aria-hidden />
        {checks.blockers} blocked
      </span>
    );
  }
  if (checks.warnings > 0 || checks.verdict === "review" || checks.verdict === "confirm") {
    return (
      <span className="flex items-center gap-1.5 text-[0.8125rem] font-semibold text-attention">
        <CircleAlert className="size-4" aria-hidden />
        {checks.verdict === "confirm"
          ? "Please confirm"
          : checks.warnings > 0
            ? `${checks.warnings} to check`
            : "Needs a look"}
      </span>
    );
  }
  if (checks.verdict === "incomplete") {
    return (
      <span className="flex items-center gap-1.5 text-[0.8125rem] font-medium text-attention">
        <Clock className="size-4" aria-hidden />
        Partly checked
      </span>
    );
  }
  return (
    <span className="flex items-center gap-1.5 text-[0.8125rem] font-semibold text-positive">
      <CircleCheck className="size-4" aria-hidden />
      All clear
    </span>
  );
}

/** One message, on a screen of its own.
 *
 *  The list answers "what is there"; this answers "is this one ready". It
 *  opens on the overview — the email itself beside what a send would use —
 *  and keeps each deeper question on its own tab, so the checks are not
 *  competing for room with the layout and the subject lines.
 */
function Detail({
  message,
  summary,
  audience,
  position,
  total,
  onStep,
  onBack,
  tab,
  onTab,
  subjectIndex,
  onPickSubject,
  prompt,
  render,
  rendering,
  buildOutcome,
  layouts,
  onBuild,
  validation,
  checking,
  onDecide,
  run,
  engagement,
  sending,
  onDispatch,
  review,
  error,
}: {
  message: MessageDetail;
  summary: MessageSummary | null;
  audience: number;
  position: number;
  total: number;
  onStep: (by: 1 | -1) => void;
  onBack: () => void;
  tab: DetailTab;
  onTab: (tab: DetailTab) => void;
  subjectIndex: number;
  onPickSubject: (index: number) => void;
  prompt: PromptRecord | null;
  render: EmailRenderDetail | null;
  rendering: boolean;
  buildOutcome: Outcome | null;
  layouts: EmailLayoutInfo[];
  onBuild: (layout?: string) => void;
  validation: ValidationDetail | null;
  checking: boolean;
  onDecide: (action: Decision, note?: string) => void;
  run: SendRunDetail | null;
  engagement: EngagementDetail | null;
  sending: boolean;
  onDispatch: (action: "start" | "pause" | "resume" | "stop") => void;
  review: DesignReview | null;
  error: string | null;
}) {
  const { activeWorkspace } = useSession();
  const developer = useDeveloperView();
  const Icon = message.channel === "email" ? Mail : MessageSquare;
  const subject =
    message.subject_previews[subjectIndex] ??
    message.subject_previews[0] ??
    "Subject lines are written when the email is built";
  const parts: [keyof MessageDetail["body_preview"], string][] = [
    ["hook", message.body_preview.hook],
    ["value", message.body_preview.value],
    ["proof", message.body_preview.proof],
    ["close", message.body_preview.close],
  ];
  const approved = message.status === "approved";
  const found = validation
    ? validation.findings.filter((finding) => finding.severity !== "note").length
    : 0;

  const tabs: { id: DetailTab; label: string; count?: number; alert?: boolean }[] = [
    { id: "overview", label: "Overview" },
    { id: "copy", label: "Copy" },
    { id: "email", label: "Email preview" },
    { id: "checks", label: "Checks", count: found, alert: found > 0 },
    { id: "subjects", label: "Subject lines", count: message.subject_previews.length },
    { id: "layout", label: "Layout" },
    { id: "send", label: "Send" },
    ...(developer ? [{ id: "prompt" as const, label: "Prompt" }] : []),
  ];

  // The one thing to do next, which is a different thing at each stage.
  const next: { label: string; icon: LucideIcon; run: () => void; busy?: boolean } = !render
    ? {
        label: rendering ? "Building…" : "Build the email",
        icon: LayoutTemplate,
        run: () => onBuild(),
        busy: rendering,
      }
    : !validation
      ? {
          label: checking ? "Checking…" : "Run the checks",
          icon: ShieldAlert,
          run: () => {
            onTab("checks");
            onDecide("check");
          },
          busy: checking,
        }
      : approved || run
        ? { label: run ? "See the send" : "Send", icon: SendIcon, run: () => onTab("send") }
        : { label: "Review & approve", icon: CircleCheck, run: () => onTab("checks") };
  const NextIcon = next.icon;

  const reach = run ? run.total : audience;

  return (
    <div className="flex flex-col gap-6 px-4 pt-7 pb-10 sm:px-8">
      <nav aria-label="Where you are" className="flex flex-wrap items-center gap-3 text-[0.8125rem]">
        <button
          type="button"
          onClick={onBack}
          className="flex h-9 cursor-pointer items-center gap-1.5 rounded-full border border-border bg-card pr-3.5 pl-2.5 font-medium text-foreground transition-colors duration-200 hover:border-border-strong"
        >
          <ChevronLeft className="size-4" aria-hidden />
          Messages
        </button>
        <span aria-hidden className="text-muted-foreground">
          /
        </span>
        <span className="min-w-0 flex-1 truncate text-subtle-foreground">{subject}</span>
        {position >= 0 && total > 1 && (
          <span className="flex items-center gap-2 text-muted-foreground">
            <button
              type="button"
              aria-label="Previous message"
              disabled={position === 0}
              onClick={() => onStep(-1)}
              className="grid size-9 cursor-pointer place-items-center rounded-full border border-border bg-card text-foreground transition-colors duration-200 hover:border-border-strong disabled:cursor-not-allowed disabled:opacity-40"
            >
              <ChevronLeft className="size-4" aria-hidden />
            </button>
            <span className="tabular">
              {position + 1} of {total}
            </span>
            <button
              type="button"
              aria-label="Next message"
              disabled={position === total - 1}
              onClick={() => onStep(1)}
              className="grid size-9 cursor-pointer place-items-center rounded-full border border-border bg-card text-foreground transition-colors duration-200 hover:border-border-strong disabled:cursor-not-allowed disabled:opacity-40"
            >
              <ChevronRight className="size-4" aria-hidden />
            </button>
          </span>
        )}
      </nav>

      <header className="flex flex-wrap items-center gap-4">
        <span
          aria-hidden
          className="grid size-12 shrink-0 place-items-center rounded-2xl bg-primary-soft text-primary-soft-foreground"
        >
          <Icon className="size-6" strokeWidth={1.8} />
        </span>
        <h1 className="min-w-0 flex-[1_1_16rem] text-[1.5rem] leading-tight font-bold tracking-[-0.025em] text-balance">
          {subject}
        </h1>
        <div className="flex flex-wrap items-center gap-2">
          {render && activeWorkspace && (
            <a
              href={renderViewUrl(activeWorkspace.id, render.message_id)}
              target="_blank"
              rel="noopener noreferrer"
              className="flex h-10 items-center gap-2 rounded-full border border-input bg-card px-4 font-medium transition-colors duration-200 hover:bg-surface-sunken"
            >
              <ExternalLink className="size-4" aria-hidden />
              Open full preview
            </a>
          )}
          <button
            type="button"
            onClick={next.run}
            disabled={next.busy}
            className="flex h-10 cursor-pointer items-center gap-2 rounded-full bg-primary px-5 font-semibold text-primary-foreground shadow-sm transition-colors duration-200 hover:bg-primary-strong active:bg-primary-deep disabled:cursor-not-allowed disabled:opacity-50"
          >
            <NextIcon className="size-4" aria-hidden />
            {next.label}
          </button>
        </div>
      </header>

      <div role="tablist" aria-label="Parts of this message" className="flex flex-wrap gap-2">
        {tabs.map(({ id, label, count, alert }) => {
          const active = tab === id;
          return (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => onTab(id)}
              className={`flex h-9 cursor-pointer items-center gap-2 rounded-full px-4 text-[0.8125rem] font-medium transition-colors duration-200 ${
                active
                  ? "bg-brand-deep text-brand-deep-foreground"
                  : "border border-border bg-card text-foreground hover:border-border-strong"
              }`}
            >
              {label}
              {count !== undefined && count > 0 && (
                <span
                  className={`tabular grid h-5 min-w-5 place-items-center rounded-full px-1.5 text-xs font-semibold ${
                    alert
                      ? "bg-destructive-soft text-destructive-soft-foreground"
                      : "bg-surface-sunken text-subtle-foreground"
                  }`}
                >
                  {count}
                </span>
              )}
            </button>
          );
        })}
      </div>

      {error && (
        <p className="rounded-xl bg-destructive-soft px-4 py-3 text-[0.8125rem] text-destructive-soft-foreground">
          {error}
        </p>
      )}

      {tab === "overview" && (
        <div className="rise flex flex-wrap items-start gap-5">
          <section aria-label="Email preview" className="panel min-w-0 flex-[999_1_26rem] overflow-hidden">
            <h2 className="px-5 pt-5 pb-3 text-[0.9375rem] font-semibold">Email preview</h2>
            <EmailPreview
              render={render}
              rendering={rendering}
              buildOutcome={buildOutcome}
              onBuild={() => onBuild()}
            />
          </section>

          <aside
            aria-label="Ready to send?"
            className="panel flex min-w-0 flex-[1_1_19rem] flex-col gap-3 p-5"
            style={{ maxWidth: "26rem" }}
          >
            <h2 className="text-[0.9375rem] font-semibold">Ready to send?</h2>

            <ReadyCard icon={Mail} title="Subject line">
              <p className="rounded-xl border border-input bg-card px-3.5 py-2.5 leading-snug">
                {subject}
              </p>
              <div className="mt-2 flex items-center gap-3 text-xs">
                {message.subject_previews.length > 1 && (
                  <button
                    type="button"
                    onClick={() => onTab("subjects")}
                    className="prose-link flex cursor-pointer items-center gap-1"
                  >
                    {message.subject_previews.length - 1} other{" "}
                    {message.subject_previews.length === 2 ? "option" : "options"}
                    <ArrowRight className="size-3.5" aria-hidden />
                  </button>
                )}
                <span className="tabular ml-auto text-muted-foreground">
                  {subject.length} characters
                </span>
              </div>
            </ReadyCard>

            <ReadyCard icon={FileSearch} title="Preview text">
              <p className="rounded-xl border border-input bg-card px-3.5 py-2.5 leading-relaxed">
                {message.preheader_preview || "—"}
              </p>
              <p className="tabular mt-2 text-right text-xs text-muted-foreground">
                {message.preheader_preview.length} characters
              </p>
            </ReadyCard>

            <ReadyCard icon={Users} title="Audience">
              <p className="rounded-xl border border-input bg-card px-3.5 py-2.5">
                <span className="block font-semibold">
                  {run ? "People this was sent to" : "All subscribers"}
                </span>
                <span className="tabular block text-xs text-muted-foreground">
                  {reach.toLocaleString()} {reach === 1 ? "person" : "people"}
                </span>
              </p>
            </ReadyCard>

            <ReadyCard icon={ShieldAlert} title="Checks">
              <div className="flex flex-wrap items-center gap-3">
                <CheckSummary checks={summary?.checks ?? null} />
                <button
                  type="button"
                  onClick={() => onTab("checks")}
                  className="prose-link ml-auto flex cursor-pointer items-center gap-1 text-xs"
                >
                  See the checks
                  <ArrowRight className="size-3.5" aria-hidden />
                </button>
              </div>
            </ReadyCard>

            <p className="text-xs leading-relaxed text-pretty text-muted-foreground">
              {approved
                ? "This message is approved. Sending starts only when you press Send."
                : "Sending unlocks once the checks pass and you approve. Nothing is sent without your approval."}
            </p>
          </aside>
        </div>
      )}

      {tab === "copy" && (
        <div className="rise flex flex-wrap items-start gap-5">
          <section aria-label="Copy" className="panel min-w-0 flex-[999_1_26rem] overflow-hidden">
            <div className="flex flex-wrap items-center gap-2 border-b border-border bg-authored-soft px-5 py-2.5">
              <Pill tone="authored" dot={false}>
                <Sparkles className="size-3" aria-hidden />
                Written by AI
              </Pill>
              <span className="text-xs text-muted-foreground">
                Shown as a subscriber whose name is not on file would see it
              </span>
            </div>
            <CopyPreview
              message={message}
              subjectIndex={subjectIndex}
              parts={parts}
              brandName={activeWorkspace?.name ?? "Your brand"}
            />
          </section>

          <aside className="panel min-w-0 flex-[1_1_19rem] p-5" style={{ maxWidth: "26rem" }}>
            <h2 className="text-[0.9375rem] font-semibold">Why this message</h2>
            {message.notes && (
              <p className="mt-2 text-[0.8125rem] leading-relaxed text-subtle-foreground">
                {message.notes}
              </p>
            )}
            {message.sources.length > 0 && (
              <>
                <p className="mt-3 text-xs font-medium text-muted-foreground">Facts taken from</p>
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
                Personalised with{" "}
                {message.tokens_used.map((token) => inWords(token).toLowerCase()).join(", ")}
              </p>
            )}
          </aside>
        </div>
      )}

      {tab === "email" && (
        <section aria-label="Email preview" className="panel rise overflow-hidden">
          <EmailPreview
            render={render}
            rendering={rendering}
            buildOutcome={buildOutcome}
            onBuild={() => onBuild()}
          />
        </section>
      )}

      {tab === "checks" && (
        <div className="rise flex max-w-[52rem] flex-col gap-4">
          <ValidationPanel
            message={message}
            render={render}
            validation={validation}
            checking={checking}
            onDecide={onDecide}
            run={run}
            engagement={engagement}
            sending={sending}
            onDispatch={onDispatch}
          />
          <ReviewPanel review={review} />
        </div>
      )}

      {tab === "subjects" && (
        <fieldset className="panel rise max-w-[52rem] p-5">
          <legend className="sr-only">Subject lines</legend>
          <h2 className="text-[0.9375rem] font-semibold">
            Subject lines · {message.subject_previews.length}
          </h2>
          <p className="mt-1 text-[0.8125rem] text-muted-foreground">
            Choose the one to read the message with.
          </p>
          <div className="mt-4 flex flex-col gap-2">
            {message.subject_previews.map((option, index) => (
              <label
                key={option}
                className={`flex cursor-pointer gap-3 rounded-xl border p-3.5 transition-colors duration-200 ${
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
                <span className="leading-snug">{option}</span>
                <span className="tabular ml-auto shrink-0 text-xs text-muted-foreground">
                  {option.length}
                </span>
              </label>
            ))}
          </div>
        </fieldset>
      )}

      {tab === "layout" && (
        <div className="rise max-w-[52rem]">
          {render ? (
            <LayoutPanel
              render={render}
              rendering={rendering}
              buildOutcome={buildOutcome}
              layouts={layouts}
              onBuild={onBuild}
            />
          ) : (
            <TabNote
              icon={LayoutTemplate}
              text="There is no layout yet. Build the email first and its design appears here."
              action={
                <Button onClick={() => onBuild()} disabled={rendering}>
                  {rendering ? "Building…" : "Build the email"}
                </Button>
              }
            />
          )}
        </div>
      )}

      {tab === "send" && (
        <div className="rise max-w-[52rem]">
          {approved || run ? (
            <DispatchPanel
              approved={approved}
              run={run}
              engagement={engagement}
              sending={sending}
              onDispatch={onDispatch}
            />
          ) : (
            <TabNote
              icon={SendIcon}
              text="This message is not approved yet. Run the checks and approve it, then it can be sent from here."
              action={
                <Button variant="soft" onClick={() => onTab("checks")}>
                  Go to the checks
                </Button>
              }
            />
          )}
        </div>
      )}

      {tab === "prompt" &&
        developer &&
        (prompt ? (
          <PromptPanel record={prompt} onClose={() => onTab("overview")} />
        ) : (
          <p className="text-[0.8125rem] text-muted-foreground">Loading the prompt…</p>
        ))}
    </div>
  );
}

/** One of the boxed facts in the "Ready to send?" column. */
function ReadyCard({
  icon: Icon,
  title,
  children,
}: {
  icon: LucideIcon;
  title: string;
  children: React.ReactNode;
}) {
  return (
    <section className="rounded-2xl border border-border p-3.5">
      <h3 className="mb-2.5 flex items-center gap-2.5 text-[0.875rem] font-semibold">
        <Icon className="size-[1.125rem] text-primary-deep" aria-hidden strokeWidth={1.9} />
        {title}
      </h3>
      {children}
    </section>
  );
}

/** What a tab says when there is nothing in it yet, with the way forward. */
function TabNote({
  icon: Icon,
  text,
  action,
}: {
  icon: LucideIcon;
  text: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="panel flex flex-col items-center px-5 py-10 text-center">
      <Icon className="size-6 text-muted-foreground" aria-hidden />
      <p className="mt-3 max-w-md text-[0.8125rem] leading-relaxed text-pretty text-muted-foreground">
        {text}
      </p>
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

/** The words, laid out for reading rather than for sending. */
function CopyPreview({
  message,
  subjectIndex,
  parts,
  brandName,
}: {
  message: MessageDetail;
  subjectIndex: number;
  parts: [keyof MessageDetail["body_preview"], string][];
  brandName: string;
}) {
  return (
    <>
      <div className="px-5 py-4">
        <p className="text-xs text-muted-foreground">
          {brandName} &lt;hello@your-domain&gt;
        </p>
        <p className="mt-1 text-base font-semibold">
          {message.subject_previews[subjectIndex] ??
            message.subject_previews[0] ??
            "Subject lines are written when the email is built"}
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
          <p className="mt-2 truncate text-xs text-muted-foreground">
            {message.cta.url}
          </p>
        )}
      </div>
    </>
  );
}

/** The compiled email at a real viewport width (M11 FE-7).
 *
 *  An iframe rather than injected markup, and a fully sandboxed one: the HTML
 *  is built from model output and from a merchant's catalogue, and the whole
 *  point of this pane is to look at it before anybody has decided it is safe.
 *  Sandboxing also stops the email's own styles reaching the dashboard around
 *  it, which is what makes the preview faithful — a preview styled by the page
 *  it sits in is showing you the wrong email.
 *
 *  The widths are the ones that matter rather than a continuous slider: 600px
 *  is the body width every layout is built to, and 390px is a phone. A toggle
 *  between two real cases gets looked at; a slider gets dragged once.
 */
function EmailPreview({
  render,
  rendering,
  buildOutcome,
  onBuild,
}: {
  render: EmailRenderDetail | null;
  rendering: boolean;
  buildOutcome: Outcome | null;
  onBuild: () => void;
}) {
  // On a phone the phone rendering is the one that fits, and the one the
  // reader is about to see anyway. This only mounts in the browser.
  const [viewport, setViewport] = useState<"desktop" | "mobile">(() =>
    typeof window !== "undefined" && window.innerWidth < 640 ? "mobile" : "desktop",
  );
  const { activeWorkspace } = useSession();
  const developer = useDeveloperView();

  if (!render) {
    return (
      <div className="px-5 py-10 text-center">
        <LayoutTemplate
          className="mx-auto size-6 text-muted-foreground"
          aria-hidden
        />
        <p className="mt-3 text-[0.8125rem] text-pretty text-muted-foreground">
          This draft has not been built into an email yet. Sendox designs it
          in your brand&rsquo;s style, then fills in the products and prices
          from your catalogue.
        </p>
        <div className="mt-4 flex justify-center">
          <Button onClick={onBuild} disabled={rendering}>
            {rendering ? "Building…" : "Build the email"}
          </Button>
        </div>
        {buildOutcome && (
          <div className="mx-auto mt-4 max-w-md text-left">
            <AgentProgress stages={BUILDING} outcome={buildOutcome} />
          </div>
        )}
      </div>
    );
  }

  const width = viewport === "desktop" ? 600 : 390;
  return (
    <>
      <div className="flex flex-wrap items-center gap-2 border-b border-border px-4 py-2">
        <div role="group" aria-label="Viewport" className="flex gap-1">
          {(
            [
              ["desktop", "Desktop", Monitor],
              ["mobile", "Mobile", Smartphone],
            ] as const
          ).map(([value, label, Icon]) => (
            <button
              key={value}
              type="button"
              aria-pressed={viewport === value}
              onClick={() => setViewport(value)}
              className={`flex cursor-pointer items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                viewport === value
                  ? "bg-primary font-semibold text-primary-foreground"
                  : "text-muted-foreground hover:bg-muted"
              }`}
            >
              <Icon className="size-3.5" aria-hidden />
              {label}
            </button>
          ))}
        </div>
        <span className="ml-auto text-xs text-muted-foreground">
          {developer && (
            <>
              {width}px · {(render.html_bytes / 1024).toFixed(0)}KB ·{" "}
              {render.layout.id} v{render.layout.version}
            </>
          )}
        </span>
        {activeWorkspace && (
          <a
            href={renderViewUrl(activeWorkspace.id, render.message_id)}
            target="_blank"
            rel="noopener noreferrer"
            className="flex items-center gap-1.5 rounded-md px-2 py-1 text-xs font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <ExternalLink className="size-3.5" aria-hidden />
            Open in a tab
          </a>
        )}
      </div>
      <div className="flex justify-center overflow-auto bg-surface-sunken p-4">
        <iframe
          key={`${render.id}-${viewport}`}
          title="The email as an inbox renders it"
          sandbox=""
          srcDoc={render.html}
          style={{ width, height: 820 }}
          className="rounded-lg border border-border bg-white"
        />
      </div>
      {/* A sandboxed frame cannot report its own height, and removing the
          sandbox to find out would mean running the email's markup with
          access to this page — the exact thing nobody has reviewed yet. So
          the frame is a fixed height that scrolls, and says so, because an
          email cut off mid-sentence with no explanation reads as a bug in
          the email rather than a bounded preview. */}
      <p className="border-t border-border px-4 py-2 text-xs text-muted-foreground">
        Scroll inside the preview to see the rest of the email.
      </p>
    </>
  );
}

/** What the model was given, in full. The M8 exit criterion made visible. */
function PromptPanel({
  record,
  onClose,
}: {
  record: PromptRecord;
  onClose: () => void;
}) {
  const { retrieval } = record;
  return (
    <section aria-label="The prompt" className="panel overflow-hidden">
      <div className="flex flex-wrap items-center gap-3 border-b border-border bg-teal-soft px-4 py-3">
        <h3 className="text-[0.8125rem] font-semibold">
          Prompt · {record.template.id} v{record.template.version}
        </h3>
        <span className="text-xs text-muted-foreground">
          {record.tokens.input.toLocaleString()} in /{" "}
          {record.tokens.output.toLocaleString()} out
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
            <p className="text-xs font-medium text-muted-foreground">
              Retrieved
            </p>
            <p className="mt-1 text-[0.8125rem]">
              {retrieval.kept} of {retrieval.considered} chunks cleared the{" "}
              {retrieval.threshold} similarity floor
              {retrieval.below_threshold > 0 &&
                `, ${retrieval.below_threshold} did not`}
              {retrieval.duplicate_sources > 0 &&
                `, ${retrieval.duplicate_sources} dropped as duplicate sources`}
              .
            </p>
          </div>
          <ul className="flex flex-col gap-1.5">
            {retrieval.chunks.map((chunk) => (
              <li key={chunk.id} className="flex items-baseline gap-2 text-xs">
                <span className="tabular font-semibold text-primary-soft-foreground">
                  {chunk.similarity.toFixed(2)}
                </span>
                <span className="truncate text-subtle-foreground">
                  {chunk.source}
                </span>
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
                  <li
                    key={chunk.id}
                    className="truncate text-xs text-muted-foreground"
                  >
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

/** Which layout, who chose it, why, and what it was styled with.
 *
 *  "Who chose it" leads because it changes how the rest reads. A layout the
 *  agent picked is a judgement to agree or disagree with; one the rule picked
 *  is what happens when the model is unavailable, and the merchant should know
 *  which of the two they are looking at before they decide it was wrong.
 */
function LayoutPanel({
  render,
  rendering,
  buildOutcome,
  layouts,
  onBuild,
}: {
  render: EmailRenderDetail;
  rendering: boolean;
  buildOutcome: Outcome | null;
  layouts: EmailLayoutInfo[];
  onBuild: (layout?: string) => void;
}) {
  const composed = (render.design_plan?.sections ?? []).length > 0;
  const developer = useDeveloperView();
  const chose = composed
    ? "Sendox designed this for this email"
    : {
        agent: "Sendox chose this layout",
        rule: "A standard layout was used",
        merchant: "You chose this layout",
      }[render.chosen_by];
  const { styling } = render;

  return (
    <div className="panel p-4">
      <div className="flex items-center gap-2">
        <LayoutTemplate className="size-4 text-muted-foreground" aria-hidden />
        <h3 className="text-[0.8125rem] font-semibold">
          {composed ? "Designed" : developer ? render.layout.id : "Layout"}
          {!composed && developer && (
            <span className="font-normal text-muted-foreground">
              {" "}
              v{render.layout.version}
            </span>
          )}
          {composed && (
            <span className="font-normal text-muted-foreground">
              {" "}
              {render.design_plan.sections?.length} sections
            </span>
          )}
        </h3>
        {render.confidence && (
          <Pill tone="neutral">{render.confidence} confidence</Pill>
        )}
      </div>
      <p className="mt-2 text-xs text-muted-foreground">{chose}</p>
      {/* A composed email's reason *is* its design idea, and the list below
          opens with that idea: shown here as well it was the same paragraph
          twice, one above the other. */}
      {render.reason && !(composed && render.design_plan?.idea) && (
        <p className="mt-1 text-[0.8125rem] leading-relaxed text-subtle-foreground">
          {render.reason}
        </p>
      )}

      {composed && <Borrowings plan={render.design_plan} />}

      {render.products.length > 0 && (
        <>
          <p className="mt-3 text-xs font-medium text-muted-foreground">
            Product blocks filled from your catalogue
          </p>
          <ul className="mt-1 flex flex-col gap-1">
            {render.products.map((product) => (
              <li
                key={product.title}
                className="truncate text-xs text-subtle-foreground"
              >
                {product.title} · {product.price}
              </li>
            ))}
          </ul>
        </>
      )}

      {/* Absent on a render the Design Agent did not write — the column's
          default is an empty object. A provenance caption is not worth
          taking the page down for, so it simply does not appear. */}
      {styling.primary && (
        <>
          <p className="mt-3 text-xs font-medium text-muted-foreground">
            Brand styling
          </p>
          <div className="mt-1 flex items-center gap-2 text-xs text-subtle-foreground">
            <span
              aria-hidden
              className="inline-block size-4 rounded border border-border"
              style={{ background: styling.primary }}
            />
            <span>
              {styling.primary}{" "}
              {styling.sources?.primary === "merchant"
                ? "from your brand"
                : "our default"}
              {developer &&
                styling.cta_contrast !== undefined &&
                ` · ${styling.cta_contrast.toFixed(1)}:1 on the button`}
            </span>
          </div>
        </>
      )}

      <label
        htmlFor="layout-override"
        className="mt-4 block text-xs font-medium text-muted-foreground"
      >
        Build it again with
      </label>
      <div className="mt-1 flex flex-wrap items-center gap-2">
        <select
          id="layout-override"
          defaultValue=""
          disabled={rendering}
          onChange={(event) => {
            const value = event.target.value;
            event.target.value = "";
            onBuild(value || undefined);
          }}
          className="h-9 min-w-0 flex-1 rounded-lg border border-input bg-card px-2 text-[0.8125rem] outline-none focus:border-ring focus:ring-2 focus:ring-ring/25 disabled:opacity-50"
        >
          <option value="">Let Sendox choose</option>
          {layouts.map((layout) => (
            <option key={layout.id} value={layout.id}>
              {developer ? `${layout.id} — ${layout.purpose}` : layout.purpose}
            </option>
          ))}
        </select>
        <Button variant="quiet" onClick={() => onBuild()} disabled={rendering}>
          {rendering ? "Building…" : "Rebuild"}
        </Button>
      </div>
      {buildOutcome && (
        <AgentProgress stages={BUILDING} outcome={buildOutcome} />
      )}
      <p className="mt-2 text-xs text-muted-foreground">
        Every build is kept. This is version {render.version} of this draft.
      </p>
    </div>
  );
}

/** What the checks found, and the decision a person makes about it (M12 FE-6).
 *
 *  The panel is ordered the way a reviewer works rather than the way the data
 *  arrives: the verdict first, because it determines whether the rest is worth
 *  reading; then what was found, blockers at the top; then the score and what
 *  it is made of, for somebody who wants to argue with it; then the decision.
 *
 *  Approve is disabled rather than hidden when the checks blocked the email.
 *  Hiding it would leave a reviewer looking for a button and concluding the
 *  feature is broken; a disabled button beside the reason is the thing that
 *  teaches them what has to change.
 *
 *  The copy's own warnings and the render's sit underneath, unchanged. They
 *  are not findings — nobody is blocked by them and no verdict counts them —
 *  but they are things the agents noticed about their own output, and a
 *  reviewer looking for what is wrong with this email wants them in the same
 *  column.
 */
function ReviewPanel({ review }: { review: DesignReview | null }) {
  /** What the design critic saw, round by round.
   *
   *  The sequence is the point. A single final score cannot show that the
   *  email got better, and "the agent improves its own design after looking
   *  at it" is the claim this step exists to support — so every round is
   *  here, with what was changed between them.
   */
  if (!review || review.rounds.length === 0) return null;

  const best = review.rounds.reduce((top, one) => (one.total > top.total ? one : top));

  return (
    <section className="panel p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-[0.8125rem] font-semibold">How it looks</h3>
        <Pill tone={best.passed ? "positive" : "attention"}>
          {best.total} of {review.criteria.length * 2}
        </Pill>
        <span className="text-xs text-muted-foreground">
          {review.rounds.length === 1
            ? "looked at once"
            : `${review.rounds.length} rounds, best kept`}
        </span>
      </div>

      <ol className="mt-3 flex flex-col gap-3">
        {review.rounds.map((round) => (
          <li key={round.round} className="border-l-2 border-border pl-3">
            <div className="flex flex-wrap items-baseline gap-2">
              <span className="text-[0.8125rem] font-medium">Round {round.round}</span>
              {round.scores && Object.keys(round.scores).length > 0 ? (
                <span className="text-xs text-muted-foreground">
                  {round.total} of {review.criteria.length * 2}
                  {round.round === best.round && " · kept"}
                </span>
              ) : (
                <span className="text-xs text-attention-soft-foreground">{round.note}</span>
              )}
            </div>

            {Object.keys(round.scores ?? {}).length > 0 && (
              <div className="mt-1 flex flex-wrap gap-1">
                {Object.entries(round.scores).map(([name, score]) => (
                  <span
                    key={name}
                    className={`rounded px-1.5 py-0.5 text-xs ${
                      score === 2
                        ? "bg-positive-soft text-positive-soft-foreground"
                        : score === 1
                          ? "bg-attention-soft text-attention-soft-foreground"
                          : "bg-destructive-soft text-destructive-soft-foreground"
                    }`}
                    title={`${name}: ${score} of 2`}
                  >
                    {name} {score}
                  </span>
                ))}
              </div>
            )}

            {round.findings.length > 0 && (
              <ul className="mt-1 flex flex-col gap-1">
                {round.findings.map((finding, index) => (
                  <li key={index} className="text-xs text-subtle-foreground">
                    <span className="font-medium">{finding.criterion}:</span> {finding.note}
                    {finding.status ? (
                      <span
                        className={
                          finding.status === "open"
                            ? "ml-1 text-attention-soft-foreground"
                            : "ml-1 text-positive"
                        }
                      >
                        ({finding.status})
                      </span>
                    ) : null}
                  </li>
                ))}
              </ul>
            )}

            {round.repairs.length > 0 && (
              <p className="mt-1 text-xs text-positive">
                Changed: {round.repairs.join("; ")}
              </p>
            )}

            {round.shots.some((shot) => shot.url) && (
              <div className="mt-2 flex gap-2">
                {round.shots
                  .filter((shot) => shot.url)
                  .map((shot) => (
                    <a
                      key={shot.width}
                      href={shot.url ?? "#"}
                      target="_blank"
                      rel="noreferrer"
                      className="text-xs underline decoration-dotted"
                    >
                      {shot.width === 375 ? "On a phone" : "On a desktop"}
                    </a>
                  ))}
              </div>
            )}
          </li>
        ))}
      </ol>
    </section>
  );
}


function ValidationPanel({
  message,
  render,
  validation,
  checking,
  onDecide,
  run,
  engagement,
  sending,
  onDispatch,
}: {
  message: MessageDetail;
  render: EmailRenderDetail | null;
  validation: ValidationDetail | null;
  checking: boolean;
  onDecide: (action: Decision, note?: string) => void;
  run: SendRunDetail | null;
  engagement: EngagementDetail | null;
  sending: boolean;
  onDispatch: (action: "start" | "pause" | "resume" | "stop") => void;
}) {
  const [note, setNote] = useState("");
  const agentNotes = [...message.warnings, ...(render?.warnings ?? [])];

  const verdictTone = {
    clean: "positive",
    review: "attention",
    confirm: "attention",
    blocked: "critical",
    incomplete: "attention",
  } as const;
  const verdictLabel = {
    clean: "Nothing found",
    review: "Needs a look",
    confirm: "Please confirm",
    blocked: "Blocked",
    incomplete: "Not fully checked",
  } as const;

  return (
    <div className="panel p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-[0.8125rem] font-semibold">Checks</h3>
        {validation && (
          <Pill tone={verdictTone[validation.verdict]}>
            {verdictLabel[validation.verdict]}
          </Pill>
        )}
        {message.status !== "draft" && (
          <Pill tone="neutral">{inWords(message.status)}</Pill>
        )}
      </div>

      {validation && render && render.validation_id !== validation.id && (
        <p className="mt-2 text-[0.8125rem] text-attention-soft-foreground">
          These checks were run against an earlier build of this email. Build
          it again to check what you are looking at.
        </p>
      )}

      {!validation ? (
        <>
          <p className="mt-2 text-[0.8125rem] text-muted-foreground">
            This draft has not been checked. The checks look for claims your
            catalogue cannot back up, language that costs deliverability, and
            copy that does not sound like your own pages.
          </p>
          <div className="mt-3">
            <Button onClick={() => onDecide("check")} disabled={checking}>
              {checking ? "Checking…" : "Run the checks"}
            </Button>
          </div>
        </>
      ) : (
        <>
          {validation.findings.length === 0 ? (
            <p className="mt-2 flex gap-2 text-[0.8125rem] text-subtle-foreground">
              <CheckCircle2
                className="mt-0.5 size-4 shrink-0 text-positive"
                aria-hidden
              />
              <span>
                Every claim in this email is backed by your catalogue or your
                own pages, and nothing in it reads as spam.
              </span>
            </p>
          ) : (
            <ul className="mt-2 flex flex-col gap-3">
              {validation.findings.map((finding, index) => (
                <FindingRow
                  key={`${finding.check}-${index}`}
                  finding={finding}
                  busy={checking}
                  onAnswer={(answer) => onDecide(answer, finding.quote)}
                />
              ))}
            </ul>
          )}

          <Confidence validation={validation} />

          <div className="mt-4 border-t border-border pt-3">
            <label
              htmlFor="decision-note"
              className="block text-xs font-medium text-muted-foreground"
            >
              Why?{" "}
              {/* Optional on approval, and the most useful text here on
                        rejection: it is the only signal the agents get about
                        what a person would not put their name to. */}
            </label>
            <textarea
              id="decision-note"
              rows={2}
              value={note}
              onChange={(event) => setNote(event.target.value)}
              placeholder="Optional on approval. On rejection, what was wrong with it."
              className="mt-1 w-full resize-y rounded-lg border border-input bg-card px-2.5 py-1.5 text-[0.8125rem] outline-none placeholder:text-muted-foreground/70 focus:border-ring focus:ring-2 focus:ring-ring/25"
            />
            <div className="mt-2 flex flex-wrap gap-2">
              <Button
                onClick={() => onDecide("approve", note)}
                disabled={checking || !validation.approvable}
              >
                Approve
              </Button>
              <Button
                variant="quiet"
                onClick={() => onDecide("reject", note)}
                disabled={checking}
              >
                Reject
              </Button>
              <Button
                variant="quiet"
                onClick={() => onDecide("check")}
                disabled={checking}
              >
                {checking ? "Checking…" : "Check again"}
              </Button>
            </div>
            {!validation.approvable && (
              <p className="mt-2 text-xs text-destructive-soft-foreground">
                {validation.verdict === "incomplete"
                  ? "Some checks could not run, so this counts as unchecked. Fix that and run them again."
                  : validation.verdict === "confirm"
                    ? "Confirm or remove each claim marked above, then approve."
                    : "Approval is blocked until what is listed above is fixed."}
              </p>
            )}
            <p className="mt-2 text-xs text-muted-foreground">
              Approving marks it ready to send.
            </p>
          </div>

          <DispatchPanel
            approved={message.status === "approved"}
            run={run}
            engagement={engagement}
            sending={sending}
            onDispatch={onDispatch}
          />
        </>
      )}

      {agentNotes.length > 0 && (
        <div className="mt-4 border-t border-border pt-3">
          <p className="text-xs font-medium text-muted-foreground">
            Also noticed while writing and building
          </p>
          <ul className="mt-1.5 flex flex-col gap-2">
            {agentNotes.map((warning) => (
              <li key={warning} className="flex gap-2 text-xs">
                <AlertTriangle
                  className="mt-0.5 size-3.5 shrink-0 text-attention"
                  aria-hidden
                />
                <span className="leading-snug text-subtle-foreground">
                  {warning}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

/** One finding. The quote matters as much as the summary: a reviewer told
 *  "a price could not be verified" without being told which price re-reads
 *  the whole email, and they will not — they will approve it. */
function FindingRow({
  finding,
  busy,
  onAnswer,
}: {
  finding: ValidationFinding;
  busy: boolean;
  onAnswer: (answer: "confirm" | "remove") => void;
}) {
  const asking = finding.severity === "confirm";
  const Icon =
    finding.severity === "blocker"
      ? ShieldAlert
      : asking || finding.severity === "warning"
        ? AlertTriangle
        : Info;
  const tone =
    finding.severity === "blocker"
      ? "text-destructive"
      : asking || finding.severity === "warning"
        ? "text-attention"
        : "text-muted-foreground";

  return (
    <li className="flex gap-2">
      <Icon className={`mt-0.5 size-4 shrink-0 ${tone}`} aria-hidden />
      <div className="min-w-0">
        <p className="text-[0.8125rem] leading-snug font-medium">
          {finding.summary}
        </p>
        {/* The quote is a sentence from the email, not a machine value.
            Monospace made the brand's own copy look like a stack trace; mono
            is for ids, hex codes and DNS records, never for something a
            person wrote. Set apart by a rule and italics instead. */}
        {finding.quote && (
          <p className="mt-1 border-l-2 border-attention/40 pl-2.5 text-xs leading-relaxed text-subtle-foreground italic">
            “{finding.quote}”
          </p>
        )}
        {finding.detail && (
          <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
            {finding.detail}
          </p>
        )}
        {/* A question with two answers, each one click. Confirming makes it
            the merchant's own statement; removing takes the sentence out. */}
        {asking && finding.quote && (
          <div className="mt-2 flex flex-wrap gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => onAnswer("confirm")}
              className="cursor-pointer rounded-md bg-primary px-2.5 py-1 text-xs font-semibold text-primary-foreground transition-colors hover:bg-primary-strong disabled:cursor-not-allowed disabled:opacity-40"
            >
              Confirm, it is true
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => onAnswer("remove")}
              className="cursor-pointer rounded-md border border-input bg-card px-2.5 py-1 text-xs font-medium text-foreground transition-colors hover:bg-surface-sunken disabled:cursor-not-allowed disabled:opacity-40"
            >
              Remove it
            </button>
          </div>
        )}
      </div>
    </li>
  );
}

/** The score, with what it is made of.
 *
 *  Shown broken down rather than as one number, because one number invites
 *  "the AI said 0.72" and the breakdown invites "the voice score is low, and
 *  here is why". The weights are shown too: they are this product's opinion
 *  about which failure costs most, and an opinion presented as arithmetic
 *  should be legible.
 */
function Confidence({ validation }: { validation: ValidationDetail }) {
  const developer = useDeveloperView();
  const rows: [string, number, number][] = [
    ["Claims stand up", validation.scores.claims, validation.weights.claims],
    ["Sounds like you", validation.scores.voice, validation.weights.voice],
    ["Will get delivered", validation.scores.spam, validation.weights.spam],
  ];
  return (
    <div className="mt-4 border-t border-border pt-3">
      <div className="flex items-baseline justify-between">
        <p className="text-xs font-medium text-muted-foreground">Confidence</p>
        <p className="tabular text-sm font-semibold">
          {(validation.confidence * 100).toFixed(0)}%
        </p>
      </div>
      <ul className="mt-1.5 flex flex-col gap-1.5">
        {rows.map(([label, score, weight]) => (
          <li key={label} className="flex items-center gap-2 text-xs">
            <span className="w-28 shrink-0 text-subtle-foreground">
              {label}
            </span>
            <span
              aria-hidden
              className="h-1.5 flex-1 overflow-hidden rounded-full bg-muted"
            >
              <span
                className="meter-fill block h-full rounded-full bg-primary"
                style={{ width: `${Math.round(score * 100)}%` }}
              />
            </span>
            <span className="tabular w-20 shrink-0 text-right whitespace-nowrap text-muted-foreground">
              {(score * 100).toFixed(0)}%
              {developer && ` · ×${weight}`}
            </span>
          </li>
        ))}
      </ul>
      {validation.checks_skipped.length > 0 && (
        <p className="mt-2 text-xs text-attention-soft-foreground">
          {developer
            ? `Did not run: ${validation.checks_skipped.join(", ")}`
            : "Some checks could not run this time."}
        </p>
      )}
    </div>
  );
}

/** Starting a send, and stopping one (M16 FE-7).
 *
 *  Only appears once the message is approved, because until then there is
 *  nothing to start and a disabled Send button beside a disabled Approve
 *  button is two controls explaining the same blocker twice.
 *
 *  Pause and Stop are separated and worded as what they do. "Cancel" would
 *  cover both and they are not the same: pause keeps the queue and resumes,
 *  stop cancels everything still waiting and cannot be undone. Somebody
 *  reaching for a button mid-send is not in a state to discover that
 *  distinction afterwards.
 */
function DispatchPanel({
  approved,
  run,
  engagement,
  sending,
  onDispatch,
}: {
  approved: boolean;
  run: SendRunDetail | null;
  engagement: EngagementDetail | null;
  sending: boolean;
  onDispatch: (action: "start" | "pause" | "resume" | "stop") => void;
}) {
  if (!approved && !run) return null;

  const tone = {
    queued: "neutral",
    sending: "accent",
    paused: "attention",
    sent: "positive",
    stopped: "critical",
    failed: "critical",
  } as const;

  if (!run) {
    return (
      <div className="mt-4 border-t border-border pt-3">
        <p className="text-xs font-medium text-muted-foreground">Send</p>
        <p className="mt-1 text-[0.8125rem] text-subtle-foreground">
          Goes to every contact who has consented to email, from your
          authenticated domain, at the rate Amazon allows.
        </p>
        <div className="mt-2">
          <Button onClick={() => onDispatch("start")} disabled={sending}>
            <SendIcon className="mr-2 size-4" aria-hidden />
            {sending ? "Starting…" : "Send it"}
          </Button>
        </div>
        <p className="mt-2 text-xs text-muted-foreground">
          This cannot be undone once a message has left.
        </p>
      </div>
    );
  }

  const percent = run.total ? Math.round((run.done / run.total) * 100) : 0;
  const live = run.status === "queued" || run.status === "sending";

  return (
    <div className="mt-4 border-t border-border pt-3">
      <div className="flex flex-wrap items-center gap-2">
        <p className="text-xs font-medium text-muted-foreground">Send</p>
        <Pill tone={tone[run.status]}>{inWords(run.status)}</Pill>
        <span className="tabular ml-auto text-xs text-muted-foreground">
          {run.done} of {run.total}
        </span>
      </div>

      <span
        aria-hidden
        className="mt-2 block h-1.5 overflow-hidden rounded-full bg-muted"
      >
        <span
          className={`meter-fill block h-full rounded-full ${live ? "in-flight" : "bg-primary"}`}
          style={{ width: `${percent}%` }}
        />
      </span>

      <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-subtle-foreground">
        <li>{run.sent} sent</li>
        {run.suppressed > 0 && (
          <li title="Addresses this account cannot reach. Not a failure.">
            {run.suppressed} skipped
          </li>
        )}
        {run.failed > 0 && (
          <li className="text-destructive">{run.failed} failed</li>
        )}
      </ul>

      {run.stop_reason && (
        <p className="mt-1.5 text-xs text-attention-soft-foreground">
          {run.stop_reason}
        </p>
      )}

      <div className="mt-3 flex flex-wrap gap-2">
        {live && (
          <>
            <Button
              variant="quiet"
              onClick={() => onDispatch("pause")}
              disabled={sending}
            >
              Pause
            </Button>
            <Button
              variant="quiet"
              onClick={() => onDispatch("stop")}
              disabled={sending}
            >
              <Square className="mr-2 size-3.5" aria-hidden />
              Stop
            </Button>
          </>
        )}
        {run.status === "paused" && (
          <>
            <Button onClick={() => onDispatch("resume")} disabled={sending}>
              Resume
            </Button>
            <Button
              variant="quiet"
              onClick={() => onDispatch("stop")}
              disabled={sending}
            >
              Stop for good
            </Button>
          </>
        )}
      </div>

      {run.status === "paused" && (
        <p className="mt-2 text-xs text-muted-foreground">
          Paused keeps the queue. Stopping cancels everyone still waiting and
          cannot be resumed.
        </p>
      )}

      {engagement && engagement.delivered > 0 && (
        <Engagement report={engagement} />
      )}
    </div>
  );
}

/** What the recipients did (M17).
 *
 *  Three figures, and the third is the one most products hide. Opens and
 *  clicks are counted per person, not per event; the machine traffic — image
 *  proxies and mail scanners fetching the pixel on delivery — is shown as its
 *  own line rather than added to the open rate, because including it inflates
 *  the number by an amount that depends on which mail clients this particular
 *  audience uses. A merchant comparing two campaigns would be comparing their
 *  subscribers' phones.
 *
 *  Nothing appears until something has been delivered. A row of 0% on a
 *  campaign sent ninety seconds ago reads as a failure rather than as a
 *  measurement that has not happened yet.
 */
function Engagement({ report }: { report: EngagementDetail }) {
  const percent = (value: number) => `${Math.round(value * 100)}%`;

  return (
    <div className="mt-4 border-t border-border pt-3">
      <p className="text-xs font-medium text-muted-foreground">Engagement</p>

      {/* Two columns, not three. The rail is about 300px wide and a third
          card turns "Click to open" into four wrapped lines. That figure is
          a sentence rather than a tile, which also suits it: it is the one
          rate whose denominator has to be said out loud. */}
      <dl className="mt-2 grid grid-cols-2 gap-2">
        <Figure
          label="Opened"
          value={percent(report.open_rate)}
          detail={`${report.openers} of ${report.delivered}`}
        />
        <Figure
          label="Clicked"
          value={percent(report.click_rate)}
          detail={`${report.clickers} ${report.clickers === 1 ? "person" : "people"}`}
        />
      </dl>

      {report.openers > 0 && (
        <p className="mt-2 text-xs text-subtle-foreground">
          <span className="tabular font-semibold">
            {percent(report.click_to_open)}
          </span>{" "}
          of the people who opened it clicked something.
        </p>
      )}

      {report.machine_opens > 0 && (
        <p className="mt-1.5 text-xs text-muted-foreground">
          A further {report.machine_opens}{" "}
          {report.machine_opens === 1 ? "open" : "opens"} came from a mail
          provider loading images by itself, which Apple Mail and Gmail do
          before anyone reads the message. Not counted above.
        </p>
      )}

      {report.links.length > 0 && (
        <ul className="stagger mt-3 flex flex-col gap-1.5 border-t border-border pt-2.5">
          {report.links.map((link) => (
            <li
              key={link.position}
              className="flex items-baseline gap-2 text-[0.8125rem]"
            >
              <span className="tabular w-6 shrink-0 text-right font-semibold text-teal">
                {link.people}
              </span>
              <span className="min-w-0 flex-1 truncate" title={link.url}>
                {link.label || link.url}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function Figure({
  label,
  value,
  detail,
}: {
  label: string;
  value: string;
  detail: string;
}) {
  return (
    <div className="rounded-lg bg-surface-sunken px-2.5 py-2">
      <dt className="text-[0.6875rem] font-medium tracking-[0.02em] text-muted-foreground uppercase">
        {label}
      </dt>
      <dd className="tabular mt-0.5 text-lg leading-none font-bold">{value}</dd>
      <dd className="mt-1 text-[0.6875rem] text-muted-foreground">{detail}</dd>
    </div>
  );
}

/** Which reference inspired which section.
 *
 *  The claim the design system rests on is that the agent designed this
 *  email rather than picking a template, and the only way a merchant can
 *  check that claim is to see where each part came from. A section marked
 *  "original" is not a gap — a plan that attributes everything is a plan
 *  flattering its own prompt.
 */
function Borrowings({ plan }: { plan: DesignPlan }) {
  const developer = useDeveloperView();
  const sections = plan.sections ?? [];
  const borrowed = new Set(
    sections
      .map((section) => section.borrowed_from?.reference)
      .filter((slug): slug is string => Boolean(slug) && slug !== "original"),
  );

  return (
    <>
      {plan.idea && (
        <p className="mt-3 text-[0.8125rem] leading-relaxed text-pretty text-subtle-foreground">
          {plan.idea}
        </p>
      )}
      <p className="mt-3 text-xs font-medium text-muted-foreground">
        {borrowed.size > 0
          ? `Inspired by ${borrowed.size} reference design${borrowed.size === 1 ? "" : "s"}`
          : "How it is laid out"}
      </p>
      <ol className="mt-1.5 flex flex-col gap-1.5">
        {sections.map((section, index) => {
          const from = section.borrowed_from?.reference;
          const original = !from || from === "original";
          return (
            <li
              key={`${section.block}-${index}`}
              className="text-xs leading-relaxed"
            >
              <span className="font-medium text-foreground">
                {developer ? section.block : inWords(section.block)}
              </span>
              <span className="text-muted-foreground">
                {" "}
                — {section.purpose}
              </span>
              <br />
              <span className="text-muted-foreground">
                {original ? (
                  "designed for this email"
                ) : (
                  <>
                    {developer ? (
                      <>
                        after <span className="font-medium text-teal">{from}</span>
                      </>
                    ) : (
                      "inspired by a reference design"
                    )}
                    {section.borrowed_from?.element
                      ? `: ${section.borrowed_from.element}`
                      : ""}
                  </>
                )}
              </span>
            </li>
          );
        })}
      </ol>
      {plan.single_reference_reason && (
        <p className="mt-2 text-xs text-muted-foreground">
          {plan.single_reference_reason}
        </p>
      )}
    </>
  );
}

/** A stored code as a person would say it: "needs_review" is "Needs review". */
function inWords(code: string): string {
  const words = code.replace(/[._-]+/g, " ").trim();
  return words ? words[0].toUpperCase() + words.slice(1) : code;
}
