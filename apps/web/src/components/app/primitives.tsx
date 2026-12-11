import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

/** A row of figures, as bordered tiles.
 *
 *  The design boxes each one — `repeat(auto-fit, minmax(190px, 1fr))`, label
 *  above, figure at 26/700 below — rather than letting them float on the
 *  canvas. On a light ground that box is what separates a reading from the
 *  prose around it; the previous naked treatment was a dark-canvas idea.
 */
export function Figures({
  items,
}: {
  items: { label: string; value: string; hint?: string }[];
}) {
  return (
    <dl className="grid gap-3.5 [grid-template-columns:repeat(auto-fit,minmax(190px,1fr))]">
      {items.map((item) => (
        <div key={item.label} className="panel flex flex-col gap-1.5 px-[1.125rem] py-4">
          <dt className="text-[0.8125rem] text-muted-foreground">{item.label}</dt>
          <dd className="tabular text-[1.625rem] font-bold tracking-[-0.02em]" style={{ fontFamily: "var(--font-poppins), var(--font-inter), sans-serif" }}>
            {item.value}
          </dd>
          {item.hint && (
            <p className="text-xs font-medium text-muted-foreground">{item.hint}</p>
          )}
        </div>
      ))}
    </dl>
  );
}

/** Each section heading carries a short coloured rule.
 *
 *  Without it the palette only reached screens that happen to have a button
 *  or a status chip on them, and a page like Brand — which has neither — came
 *  out greyscale. The marker is the cheapest place to put colour that is
 *  structural rather than decorative: it marks where a section starts, which
 *  is a thing the eye wants anyway.
 *
 *  `tone` is the section's kind, not a free choice of colour. Leaving it
 *  unset gives the default, so no caller has to think about it.
 */
export function Section({
  title,
  description,
  action,
  tone = "primary",
  children,
}: {
  title?: string;
  description?: string;
  action?: ReactNode;
  tone?: "primary" | "teal" | "authored" | "attention" | "neutral";
  children: ReactNode;
}) {
  const marker = {
    primary: "bg-primary",
    teal: "bg-teal",
    authored: "bg-authored",
    attention: "bg-attention",
    neutral: "bg-border-strong",
  }[tone];

  return (
    <section className="px-4 sm:px-8 pt-6">
      {(title || description || action) && (
        <div className="mb-3.5 flex flex-wrap items-end gap-3">
          <div className="flex flex-col gap-1">
            {title && (
              <h2 className="flex items-center gap-2.5 text-base font-semibold">
                <span
                  aria-hidden
                  className={`inline-block h-[1.0625rem] w-[3px] shrink-0 rounded-full ${marker}`}
                />
                {title}
              </h2>
            )}
            {description && (
              <p className="max-w-prose text-[0.8125rem] leading-relaxed text-muted-foreground">
                {description}
              </p>
            )}
          </div>
          {action && <div className="ml-auto flex flex-wrap gap-2">{action}</div>}
        </div>
      )}
      {children}
    </section>
  );
}

/** An empty screen is an invitation to act, so it always carries the action.
 *
 *  The icon sits in the design's soft indigo square rather than a ring: a panel
 *  holding only two lines of grey text reads as a page that failed to load.
 */
export function EmptyState({
  icon: Icon,
  headline,
  body,
  action,
}: {
  icon: LucideIcon;
  headline: string;
  body: string;
  action?: ReactNode;
}) {
  return (
    <div className="panel flex flex-col items-center px-4 sm:px-8 py-12 text-center">
      <div className="grid size-12 place-items-center rounded-xl bg-teal-soft">
        <Icon className="size-5 text-teal" aria-hidden strokeWidth={2} />
      </div>
      <p className="mt-4 font-semibold">{headline}</p>
      <p className="mt-1.5 max-w-sm leading-relaxed text-muted-foreground">{body}</p>
      {action && <div className="mt-5">{action}</div>}
    </div>
  );
}

/** The design's status chip: a quiet grey pill for every state, and only the
 *  dot inside it takes the status colour — green for approved, amber for
 *  something to look at, red for a failure. A chip without the dot carries
 *  its own icon, and keeps the tonal fill so it still reads as a kind. */
export function Pill({
  tone = "neutral",
  dot = true,
  children,
}: {
  tone?: "neutral" | "positive" | "attention" | "critical" | "accent" | "teal" | "authored";
  /** The leading dot. Off for a chip that carries its own icon. */
  dot?: boolean;
  children: ReactNode;
}) {
  const fills = {
    neutral: "bg-muted text-subtle-foreground",
    positive: "bg-positive-soft text-positive-soft-foreground",
    attention: "bg-attention-soft text-attention-soft-foreground",
    critical: "bg-destructive-soft text-destructive-soft-foreground",
    accent: "bg-primary-soft text-primary-soft-foreground",
    teal: "bg-teal-soft text-teal",
    authored: "bg-authored-soft text-authored",
  } as const;
  const dots = {
    neutral: "bg-muted-foreground",
    positive: "bg-primary",
    attention: "bg-attention",
    critical: "bg-destructive",
    accent: "bg-primary",
    teal: "bg-teal",
    authored: "bg-authored",
  } as const;
  return (
    <span
      className={`inline-flex shrink-0 items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-semibold whitespace-nowrap ${
        dot ? fills.neutral : fills[tone]
      }`}
    >
      {dot && <span aria-hidden className={`size-1.5 shrink-0 rounded-full ${dots[tone]}`} />}
      {children}
    </span>
  );
}

/** The one button style, in two weights, at the design's 40px.
 *
 *  Primary darkens to the pressed indigo rather than filtering its own fill:
 *  brightness() on #4F46E5 washes it grey before it darkens.
 */
export function Button({
  variant = "primary",
  type = "button",
  onClick,
  disabled,
  children,
}: {
  variant?: "primary" | "quiet" | "soft";
  type?: "button" | "submit";
  onClick?: () => void;
  disabled?: boolean;
  children: ReactNode;
}) {
  const styles = {
    primary:
      "bg-primary font-semibold text-primary-foreground hover:bg-primary-strong active:bg-primary-deep",
    quiet:
      "border border-input bg-card font-medium text-foreground hover:bg-surface-sunken",
    // The tinted one: an action that matters but is not the one on the page.
    soft: "bg-primary-soft font-semibold text-primary-soft-foreground hover:bg-[#e6f0cf]",
  } as const;
  return (
    <button
      type={type}
      onClick={onClick}
      disabled={disabled}
      className={`inline-flex h-10 shrink-0 cursor-pointer items-center justify-center rounded-full px-5 transition-colors duration-200 disabled:cursor-not-allowed disabled:opacity-40 ${styles[variant]}`}
    >
      {children}
    </button>
  );
}

export function Mono({ children }: { children: ReactNode }) {
  return <span className="font-mono text-xs text-muted-foreground">{children}</span>;
}

/** A table that reads as one surface: a sunken header strip, hairline rules
 *  between rows, hover instead of banding. */
export function Table({
  columns,
  children,
  footer,
}: {
  columns: { label: string; align?: "left" | "right" }[];
  children: ReactNode;
  footer?: ReactNode;
}) {
  return (
    <div className="panel overflow-hidden">
      <div className="overflow-x-auto">
        <table className="w-full">
          <thead>
            <tr className="bg-surface-sunken">
              {columns.map((column) => (
                <th
                  key={column.label}
                  className={`px-4 py-3 text-xs font-medium text-muted-foreground ${
                    column.align === "right" ? "text-right" : "text-left"
                  }`}
                >
                  {column.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-muted">{children}</tbody>
        </table>
      </div>
      {footer && (
        <div className="flex flex-wrap items-center gap-3 border-t border-border px-4 py-3 text-[0.8125rem] text-subtle-foreground">
          {footer}
        </div>
      )}
    </div>
  );
}

/** The design's tabs: a row of pills, the chosen one in the deep green, each
 *  with an optional count. One row on every screen that has tabs. */
export function PillTabs<T extends string>({
  tabs,
  value,
  onChange,
  label,
}: {
  tabs: { id: T; label: string; count?: number | string }[];
  value: T;
  onChange: (id: T) => void;
  label: string;
}) {
  return (
    <div role="tablist" aria-label={label} className="flex flex-wrap items-center gap-2">
      {tabs.map((tab) => {
        const active = tab.id === value;
        return (
          <button
            key={tab.id}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => onChange(tab.id)}
            className={`flex h-9 cursor-pointer items-center gap-2 rounded-full px-4 text-[0.8125rem] font-medium whitespace-nowrap transition-colors duration-200 ${
              active
                ? "bg-brand-deep text-brand-deep-foreground"
                : "border border-border bg-card text-subtle-foreground hover:border-border-strong hover:text-foreground"
            }`}
          >
            {tab.label}
            {tab.count !== undefined && (
              <span
                className={`tabular rounded-full px-2 py-px text-xs font-semibold ${
                  active ? "bg-primary text-primary-foreground" : "bg-surface-sunken text-subtle-foreground"
                }`}
              >
                {tab.count}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}

/** The design's two- or three-way switch: a sunken track, the chosen option
 *  raised on a white tile. */
export function Segmented<T extends string>({
  options,
  value,
  onChange,
  label,
}: {
  options: { id: T; label: ReactNode }[];
  value: T;
  onChange: (id: T) => void;
  label: string;
}) {
  return (
    <div
      role="radiogroup"
      aria-label={label}
      className="inline-flex max-w-full flex-wrap items-center gap-0.5 rounded-xl bg-surface-sunken p-1"
    >
      {options.map((option) => {
        const active = option.id === value;
        return (
          <button
            key={option.id}
            type="button"
            role="radio"
            aria-checked={active}
            onClick={() => onChange(option.id)}
            className={`flex h-8 cursor-pointer items-center gap-1.5 rounded-lg px-3.5 text-[0.8125rem] transition-colors duration-200 ${
              active
                ? "bg-card font-semibold text-foreground shadow-sm"
                : "font-medium text-muted-foreground hover:text-foreground"
            }`}
          >
            {option.label}
          </button>
        );
      })}
    </div>
  );
}
