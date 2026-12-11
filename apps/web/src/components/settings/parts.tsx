import { ChevronDown, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

import type { MemberRole } from "@/lib/api";

/** The pieces every settings card is built from, so the cards agree on
 *  padding, label size and what a field looks like without each one
 *  restating it. */

export const FIELD =
  "h-10 w-full min-w-0 rounded-lg border border-input bg-card px-3 text-[0.875rem] outline-none transition placeholder:text-muted-foreground/70 focus:border-ring focus:ring-2 focus:ring-ring/25 disabled:cursor-not-allowed disabled:bg-surface-sunken disabled:text-subtle-foreground";

export function SettingsCard({
  title,
  caption,
  action,
  children,
}: {
  title: string;
  caption?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="panel flex min-w-0 flex-col gap-4 p-5">
      <div className="flex flex-wrap items-start gap-x-3 gap-y-2">
        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          <h2 className="text-[0.9375rem] font-semibold tracking-[-0.01em]">{title}</h2>
          {caption && (
            <p className="text-[0.8125rem] leading-snug text-pretty text-muted-foreground">
              {caption}
            </p>
          )}
        </div>
        {action && <div className="flex shrink-0 flex-wrap items-center gap-2">{action}</div>}
      </div>
      {children}
    </section>
  );
}

export function FieldLabel({
  htmlFor,
  required,
  children,
}: {
  htmlFor: string;
  required?: boolean;
  children: ReactNode;
}) {
  return (
    <label htmlFor={htmlFor} className="text-[0.8125rem] font-medium">
      {children}
      {required && (
        <span aria-hidden className="ml-1 text-destructive">
          *
        </span>
      )}
    </label>
  );
}

/** A label over its control, with an optional line underneath. */
export function FormField({
  id,
  label,
  required,
  hint,
  children,
}: {
  id: string;
  label: string;
  required?: boolean;
  hint?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <FieldLabel htmlFor={id} required={required}>
        {label}
      </FieldLabel>
      {children}
      {hint && <p className="text-xs text-pretty text-muted-foreground">{hint}</p>}
    </div>
  );
}

/** A text input, optionally with an icon sitting inside its left edge. */
export function TextInput({
  id,
  icon: Icon,
  value,
  onChange,
  type = "text",
  placeholder,
  disabled,
  readOnly,
  required,
  minLength,
  autoComplete,
  ariaLabel,
}: {
  id: string;
  icon?: LucideIcon;
  value: string;
  onChange?: (value: string) => void;
  type?: "text" | "email" | "url";
  placeholder?: string;
  disabled?: boolean;
  readOnly?: boolean;
  required?: boolean;
  minLength?: number;
  autoComplete?: string;
  ariaLabel?: string;
}) {
  return (
    <div className="relative min-w-0 flex-1">
      {Icon && (
        <Icon
          aria-hidden
          className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-subtle-foreground"
          strokeWidth={1.9}
        />
      )}
      <input
        id={id}
        type={type}
        value={value}
        onChange={(event) => onChange?.(event.target.value)}
        placeholder={placeholder}
        disabled={disabled}
        readOnly={readOnly}
        required={required}
        minLength={minLength}
        autoComplete={autoComplete}
        aria-label={ariaLabel}
        className={`${FIELD} ${Icon ? "pl-9" : ""}`}
      />
    </div>
  );
}

/** A native select dressed as the design's field: own chevron, optional icon. */
export function SelectInput({
  id,
  icon: Icon,
  value,
  onChange,
  options,
  disabled,
  ariaLabel,
}: {
  id: string;
  icon?: LucideIcon;
  value: string;
  onChange: (value: string) => void;
  options: { value: string; label: string }[];
  disabled?: boolean;
  ariaLabel?: string;
}) {
  return (
    <div className="relative min-w-0">
      {Icon && (
        <Icon
          aria-hidden
          className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-subtle-foreground"
          strokeWidth={1.9}
        />
      )}
      <select
        id={id}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        disabled={disabled}
        aria-label={ariaLabel}
        className={`${FIELD} cursor-pointer appearance-none truncate pr-9 ${Icon ? "pl-9" : ""}`}
      >
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
      <ChevronDown
        aria-hidden
        className="pointer-events-none absolute top-1/2 right-3 size-4 -translate-y-1/2 text-subtle-foreground"
      />
    </div>
  );
}

export function ErrorLine({ children }: { children: ReactNode }) {
  return (
    <p
      role="alert"
      className="rounded-lg bg-destructive-soft px-3.5 py-2.5 text-[0.8125rem] text-destructive-soft-foreground"
    >
      {children}
    </p>
  );
}

export function InfoLine({ children }: { children: ReactNode }) {
  return (
    <div
      role="status"
      aria-live="polite"
      className="rounded-lg bg-primary-soft px-3.5 py-2.5 text-[0.8125rem] leading-relaxed text-primary-soft-foreground"
    >
      {children}
    </div>
  );
}

/** The round initials mark a person is shown with. */
export function Avatar({ name }: { name: string }) {
  return (
    <span
      aria-hidden
      className="grid size-9 shrink-0 place-items-center rounded-full bg-primary-soft text-xs font-bold text-primary-soft-foreground"
    >
      {initials(name)}
    </span>
  );
}

export function initials(name: string): string {
  const words = name
    .split("@")[0]
    .trim()
    .split(/[^\p{L}\p{N}]+/u)
    .filter(Boolean);
  if (words.length === 0) return "–";
  if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
  return (words[0][0] + words[1][0]).toUpperCase();
}

/** The role as the people in a shop would say it: whoever owns the workspace
 *  is the merchant, and everybody else is on their team. */
export function roleLabel(role: MemberRole): string {
  return role === "owner" ? "Merchant" : "Team member";
}

/** The four roles by name, for the one place a role is chosen. */
export const ROLE_NAMES: Record<MemberRole, string> = {
  viewer: "Viewer",
  editor: "Editor",
  admin: "Admin",
  owner: "Owner",
};

export const RANK: Record<MemberRole, number> = {
  viewer: 0,
  editor: 1,
  admin: 2,
  owner: 3,
};

export function canManage(role: MemberRole | null): boolean {
  return role !== null && RANK[role] >= RANK.admin;
}

export function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

/** A link dressed as one of the pill buttons, for an action that goes
 *  somewhere instead of doing something. */
export const SOFT_LINK =
  "inline-flex h-10 shrink-0 items-center justify-center gap-2 rounded-full bg-primary-soft px-5 text-[0.875rem] font-semibold text-primary-soft-foreground transition-colors duration-200 hover:bg-[#e6f0cf]";
