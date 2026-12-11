"use client";

import { Sparkles } from "lucide-react";
import { useRouter } from "next/navigation";
import { useId, useState, type ReactNode, type Ref } from "react";

/** The one place a message is asked for, drawn the same on every screen.
 *
 *  A line of what to send, and a button. Messages owns the real thing — it
 *  writes the draft where the box is. Everywhere else it is `QuickPrompt`,
 *  which carries what was typed over to Messages.
 */
export function PromptBar({
  value,
  onChange,
  onSubmit,
  action = "Write a draft",
  busyLabel = "Writing…",
  busy = false,
  ready = true,
  heading = "What should we send next?",
  description = "Describe in one line the email you want to send.",
  placeholder = "First cold snap — write to people who have never bought from us",
  inputRef,
  below,
  children,
}: {
  value: string;
  onChange: (text: string) => void;
  onSubmit: () => void;
  action?: string;
  busyLabel?: string;
  busy?: boolean;
  /** False when the AI writer is not connected on this server. */
  ready?: boolean;
  heading?: string;
  description?: string;
  placeholder?: string;
  inputRef?: Ref<HTMLInputElement>;
  /** Quiet links under the box: other ways to start. */
  below?: ReactNode;
  /** What the request led to: a question back, progress, an error. */
  children?: ReactNode;
}) {
  const id = useId();
  return (
    <section
      aria-label="Write a new message"
      className="rounded-3xl border border-primary/25 p-6 sm:p-8"
      style={{
        background:
          "linear-gradient(110deg, var(--primary-soft) 0%, var(--primary-wash) 55%, var(--accent) 100%)",
      }}
    >
      <div className="min-w-0 max-w-[50rem]">
        {!ready && (
          <p className="mb-3 flex items-center gap-2 text-xs font-semibold text-attention-soft-foreground">
            <span aria-hidden className="size-1.5 rounded-full bg-attention" />
            The AI writer is not set up on this server yet
          </p>
        )}
        <h2 className="text-[1.4375rem] leading-tight font-bold tracking-[-0.025em] text-balance">
          {heading}
        </h2>
        <p className="mt-2 max-w-[44rem] leading-relaxed text-pretty text-subtle-foreground">
          {description}
        </p>

        <form
          onSubmit={(event) => {
            event.preventDefault();
            onSubmit();
          }}
          className="brief-box mt-5 flex items-center gap-2 rounded-full border border-border bg-card py-1.5 pr-1.5 pl-5"
        >
          <Sparkles className="size-4 shrink-0 text-primary-deep" aria-hidden />
          <label htmlFor={id} className="sr-only">
            What should this message do?
          </label>
          <input
            id={id}
            ref={inputRef}
            value={value}
            onChange={(event) => onChange(event.target.value)}
            disabled={busy || !ready}
            placeholder={placeholder}
            className="h-10 min-w-0 flex-1 bg-transparent outline-none placeholder:text-muted-foreground/80 disabled:opacity-50"
          />
          <button
            type="submit"
            disabled={busy || value.trim().length < 3}
            className="brief-go h-10 shrink-0 cursor-pointer rounded-full bg-primary px-5 font-semibold text-primary-foreground transition-colors duration-200 hover:bg-primary-strong active:bg-primary-deep disabled:cursor-not-allowed disabled:opacity-50"
          >
            {busy ? busyLabel : action}
          </button>
        </form>

        {below && (
          <div className="mt-3.5 flex flex-wrap items-center gap-x-4 gap-y-2 text-[0.8125rem]">
            {below}
          </div>
        )}
        {children}
      </div>
    </section>
  );
}

/** The same bar on a screen that does not write: it hands the line to Messages. */
export function QuickPrompt({
  ready = true,
  heading,
  description,
  placeholder,
}: {
  ready?: boolean;
  heading?: string;
  description?: string;
  placeholder?: string;
}) {
  const router = useRouter();
  const [goal, setGoal] = useState("");
  return (
    <PromptBar
      value={goal}
      onChange={setGoal}
      onSubmit={() => {
        const text = goal.trim();
        if (text.length >= 3) router.push(`/messages?goal=${encodeURIComponent(text)}`);
      }}
      ready={ready}
      heading={heading}
      description={description}
      placeholder={placeholder}
    />
  );
}
