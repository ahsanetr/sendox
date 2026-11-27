import type { ItemStatus, ProbeStatus } from "@/lib/api";

/* These started as throwaway chrome for the /dev page and drifted into Settings
 * and Brand, carrying a hardcoded zinc/sky/rose palette with them. That made
 * two design systems in one app: the token-driven one in components/app, and
 * this. Everything here now reads the same custom properties as the rest, so a
 * change of colour scheme reaches the whole product rather than half of it.
 *
 * Role and status colours are the one place raw hues survive, because they are
 * a legend — four roles the eye has to tell apart at a glance — rather than
 * brand colour. They are pinned to the chart ramp, which every scheme defines.
 */

const STATUS_STYLE: Record<ItemStatus | ProbeStatus, string> = {
  done: "bg-positive-soft text-positive-soft-foreground",
  ok: "bg-positive-soft text-positive-soft-foreground",
  partial: "bg-attention-soft text-attention-soft-foreground",
  in_progress: "bg-primary-soft text-primary-soft-foreground",
  planned: "bg-muted text-subtle-foreground",
  error: "bg-destructive-soft text-destructive-soft-foreground",
};

const STATUS_LABEL: Record<ItemStatus | ProbeStatus, string> = {
  done: "done",
  ok: "ok",
  partial: "partial",
  in_progress: "in progress",
  planned: "planned",
  error: "error",
};

export function Badge({ status }: { status: ItemStatus | ProbeStatus }) {
  return (
    <span
      className={`inline-flex shrink-0 items-center rounded-md px-2 py-0.5 text-[0.6875rem] font-semibold ${STATUS_STYLE[status]}`}
    >
      {STATUS_LABEL[status]}
    </span>
  );
}

export function Dot({ status }: { status: ProbeStatus }) {
  const color = status === "ok" ? "bg-positive" : "bg-destructive";
  return (
    <span className="relative flex h-2.5 w-2.5 shrink-0">
      {status === "ok" && (
        <span
          className={`absolute inline-flex h-full w-full animate-ping rounded-full ${color} opacity-60`}
        />
      )}
      <span className={`relative inline-flex h-2.5 w-2.5 rounded-full ${color}`} />
    </span>
  );
}

export function Card({
  title,
  subtitle,
  action,
  children,
}: {
  title: string;
  subtitle?: string;
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section className="panel">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-4">
        <div>
          <h2 className="text-sm font-semibold tracking-tight">{title}</h2>
          {subtitle && (
            <p className="mt-0.5 text-xs text-muted-foreground">{subtitle}</p>
          )}
        </div>
        {action}
      </header>
      <div className="p-5">{children}</div>
    </section>
  );
}

export function Button({
  onClick,
  disabled,
  tone = "primary",
  children,
}: {
  onClick: () => void;
  disabled?: boolean;
  /** "danger" for anything that removes or revokes. The primary colour means
   *  "this is the thing to do"; a destructive action is never that. */
  tone?: "primary" | "danger";
  children: React.ReactNode;
}) {
  const tones = {
    primary: "bg-primary text-primary-foreground hover:bg-primary-strong",
    danger:
      "border border-destructive/40 bg-card text-destructive hover:bg-destructive-soft",
  } as const;
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className={`inline-flex h-9 cursor-pointer items-center justify-center rounded-lg px-3.5 text-[0.8125rem] font-semibold transition-colors duration-200 disabled:cursor-not-allowed disabled:opacity-40 ${tones[tone]}`}
    >
      {children}
    </button>
  );
}

export function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: React.ReactNode;
}) {
  return (
    <label className="flex flex-col gap-1">
      <span className="text-xs font-medium text-foreground">{label}</span>
      {children}
      {hint && <span className="text-xs text-muted-foreground">{hint}</span>}
    </label>
  );
}

/** The design's control: 40px tall on the darker #CBD5E1 edge that tells an
 *  input apart from the card it sits on. */
export const inputClass =
  "h-10 w-full rounded-lg border border-input bg-card px-3 text-sm text-foreground outline-none transition placeholder:text-muted-foreground/70 focus:border-ring focus:ring-2 focus:ring-ring/25 disabled:opacity-50";

/** A native select at the same 40px as every other control. Native on purpose:
 *  the design draws a plain select, and a custom listbox would be one more
 *  thing to keep accessible for no gain in a four-item role menu. */
export const selectClass =
  "h-10 rounded-lg border border-input bg-card px-2.5 text-sm text-foreground outline-none transition focus:border-ring focus:ring-2 focus:ring-ring/25 disabled:opacity-50";

export function Note({ children }: { children: React.ReactNode }) {
  return (
    <p className="rounded-lg bg-primary-soft px-3 py-2 text-xs text-primary-soft-foreground">
      {children}
    </p>
  );
}

export function RoleBadge({ role }: { role: string }) {
  // A legend, not brand colour: four roles the eye has to tell apart at a
  // glance. They use the design's tonal pairs rather than a tint of the chart
  // ramp, because a 12% tint of #10B981 on white leaves the text below 3:1.
  const tone: Record<string, string> = {
    owner: "bg-primary-soft text-primary-soft-foreground",
    admin: "bg-attention-soft text-attention-soft-foreground",
    editor: "bg-positive-soft text-positive-soft-foreground",
    viewer: "bg-muted text-subtle-foreground",
  };
  return (
    <span
      className={`inline-flex shrink-0 items-center rounded-md px-2 py-0.5 text-[0.6875rem] font-semibold ${tone[role] ?? tone.viewer}`}
    >
      {role}
    </span>
  );
}

export function ErrorNote({ children }: { children: React.ReactNode }) {
  return (
    <p className="rounded-lg bg-destructive-soft px-3 py-2 text-xs text-destructive-soft-foreground">
      {children}
    </p>
  );
}
