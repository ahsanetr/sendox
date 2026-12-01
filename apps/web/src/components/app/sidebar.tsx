"use client";

import {
  BookOpen,
  Boxes,
  ShieldCheck,
  ChevronDown,
  Home,
  Mail,
  Palette,
  PenLine,
  Send,
  Settings,
  Sparkles,
  Users,
  Workflow,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";
import type { LucideIcon } from "lucide-react";

import { useSession } from "@/lib/session";

const NAV: { href: string; label: string; icon: LucideIcon }[] = [
  { href: "/", label: "Home", icon: Home },
  { href: "/messages", label: "Messages", icon: PenLine },
  { href: "/campaigns", label: "Campaigns", icon: Mail },
  { href: "/flows", label: "Flows", icon: Workflow },
  { href: "/contacts", label: "Contacts", icon: Users },
  { href: "/brand", label: "Brand", icon: Sparkles },
  { href: "/guidelines", label: "Guidelines", icon: Palette },
  { href: "/templates", label: "Library", icon: BookOpen },
  { href: "/sending", label: "Sending", icon: Send },
];

const SECONDARY: { href: string; label: string; icon: LucideIcon }[] = [
  { href: "/settings", label: "Settings", icon: Settings },
  { href: "/dev", label: "System", icon: Boxes },
];

/** The rail, as the approved design draws it: a white surface the width of the
 *  canvas's left edge, holding the mark, the workspace you are in, and the
 *  screens that exist.
 *
 *  Only screens that exist. The design also shows Strategy, Insights and a
 *  Copilot card, which belong to modules not yet built — a link that leads
 *  nowhere teaches the person using it to distrust the rest of the rail.
 */
export function Sidebar() {
  const pathname = usePathname();
  const { me, activeWorkspace, setActiveWorkspaceId } = useSession();
  const [switcherOpen, setSwitcherOpen] = useState(false);

  return (
    <aside className="sticky top-0 flex h-screen w-60 shrink-0 flex-col gap-6 border-r border-sidebar-border bg-sidebar px-3.5 py-5 text-sidebar-foreground">
      <Link href="/" className="flex items-center gap-2.5 px-2">
        <span className="grid size-[30px] place-items-center rounded-lg bg-primary">
          <Send
            className="size-4 text-primary-foreground"
            strokeWidth={2.2}
            aria-hidden
          />
        </span>
        <span className="text-[1.125rem] font-bold tracking-[-0.02em] text-foreground">
          Sendox
        </span>
      </Link>

      {/* The workspace is the most consequential piece of state in the app —
          everything below is scoped to it — so it is named at the top of the
          rail, not buried in a menu. */}
      {me && (
        <div className="relative">
          <button
            type="button"
            onClick={() => setSwitcherOpen((open) => !open)}
            aria-expanded={switcherOpen}
            className="flex min-h-11 w-full cursor-pointer items-center gap-2.5 rounded-[0.625rem] border border-border bg-card px-2.5 py-2 text-left transition-colors duration-200 hover:bg-surface-sunken"
          >
            <span className="grid size-[26px] shrink-0 place-items-center rounded-md bg-foreground text-[0.6875rem] font-bold text-card">
              {initials(activeWorkspace?.name)}
            </span>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-[0.8125rem] font-semibold text-foreground">
                {activeWorkspace?.name ?? "No workspace"}
              </span>
              <span className="block truncate text-xs text-muted-foreground">
                {me.workspaces.length > 1
                  ? `${me.workspaces.length} workspaces`
                  : "Prototype plan"}
              </span>
            </span>
            <ChevronDown
              className="size-4 shrink-0 text-muted-foreground"
              aria-hidden
            />
          </button>

          {switcherOpen && (
            // The one place a shadow is right: cards sit on the canvas and need
            // only a border, but this floats over the navigation beneath it and
            // has to read as a layer rather than as part of the rail.
            <div className="absolute inset-x-0 top-full z-20 mt-1.5 overflow-hidden rounded-[0.625rem] border border-border bg-popover shadow-lg shadow-slate-900/10">
              {me.workspaces.map((workspace) => (
                <button
                  key={workspace.id}
                  type="button"
                  onClick={() => {
                    setActiveWorkspaceId(workspace.id);
                    setSwitcherOpen(false);
                  }}
                  className={`block w-full cursor-pointer truncate px-3 py-2.5 text-left text-[0.8125rem] transition-colors duration-200 hover:bg-surface-sunken ${
                    workspace.id === activeWorkspace?.id
                      ? "font-semibold text-primary-soft-foreground"
                      : "text-subtle-foreground"
                  }`}
                >
                  {workspace.name}
                </button>
              ))}
              <Link
                href="/settings"
                onClick={() => setSwitcherOpen(false)}
                className="block border-t border-border px-3 py-2.5 text-[0.8125rem] text-subtle-foreground transition-colors hover:bg-surface-sunken"
              >
                Manage workspaces
              </Link>
            </div>
          )}
        </div>
      )}

      <nav className="min-h-0 flex-1 overflow-y-auto" aria-label="Main">
        <ul className="flex flex-col gap-0.5">
          {NAV.map((item) => (
            <li key={item.href}>
              <NavLink item={item} pathname={pathname} />
            </li>
          ))}
        </ul>

        <ul className="mt-6 flex flex-col gap-0.5 border-t border-sidebar-border pt-5">
          {SECONDARY.map((item) => (
            <li key={item.href}>
              <NavLink item={item} pathname={pathname} />
            </li>
          ))}
          {/* Only for the addresses in PLATFORM_ADMINS. Hiding the link is a
              courtesy, not the control — the API answers 404 to everyone
              else whether or not they found the URL. */}
          {me?.platform_admin && (
            <li>
              <NavLink
                item={{ href: "/admin", label: "Operator", icon: ShieldCheck }}
                pathname={pathname}
              />
            </li>
          )}
        </ul>
      </nav>

      {/* The design puts a Copilot card here. The copilot is an R4 module, so
          the slot states where the build has got to instead of advertising a
          button that cannot answer. */}
      <div className="flex flex-col gap-1.5 rounded-xl border border-primary-soft bg-primary-wash p-3.5">
        <span className="text-[0.8125rem] font-semibold text-foreground">
          Prototype build
        </span>
        <span className="text-xs leading-relaxed text-subtle-foreground">
          Campaigns, flows and the AI copilot arrive in later releases. What
          works today is listed on{" "}
          <Link href="/dev" className="prose-link">
            System
          </Link>
          .
        </span>
      </div>
    </aside>
  );
}

function NavLink({
  item,
  pathname,
}: {
  item: { href: string; label: string; icon: LucideIcon };
  pathname: string;
}) {
  const active =
    item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
  const Icon = item.icon;
  return (
    <Link
      href={item.href}
      aria-current={active ? "page" : undefined}
      className={`flex items-center gap-3 rounded-lg px-3 py-2.5 transition-colors duration-200 ${
        active
          ? "bg-sidebar-accent font-semibold text-sidebar-accent-foreground"
          : "font-medium text-sidebar-foreground hover:bg-surface-sunken"
      }`}
    >
      {/* The icon carries the colour, the label carries the weight. Ten
          identically grey icons read as furniture; tinting them is what makes
          the rail scannable without shouting. */}
      <Icon
        className={`size-[1.125rem] shrink-0 transition-colors duration-200 ${
          active ? "text-sidebar-accent-foreground" : "text-teal/70"
        }`}
        aria-hidden
        strokeWidth={2}
      />
      {item.label}
    </Link>
  );
}

function initials(name: string | undefined): string {
  if (!name) return "—";
  const words = name.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) return "—";
  if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
  return (words[0][0] + words[1][0]).toUpperCase();
}
