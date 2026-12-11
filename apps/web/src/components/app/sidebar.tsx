"use client";

import {
  Activity,
  BookOpen,
  ChevronDown,
  Users,
  Home,
  Image as ImageIcon,
  LogOut,
  Mail,
  Megaphone,
  Palette,
  Send,
  Shield,
  SlidersVertical,
  Workflow,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";
import type { LucideIcon } from "lucide-react";

import { getMessages, logout } from "@/lib/api";
import { useSession } from "@/lib/session";
import { usePolledResource } from "@/lib/use-polled-resource";

type Item = { href: string; label: string; icon: LucideIcon };

// Grouped the way the design groups them: what you do every day, then what
// Sendox knows about the brand, then how mail gets out of the door.
const GROUPS: { title?: string; items: Item[] }[] = [
  {
    items: [
      { href: "/", label: "Home", icon: Home },
      { href: "/messages", label: "Email", icon: Mail },
      { href: "/campaigns", label: "Campaigns", icon: Megaphone },
      { href: "/flows", label: "Flows", icon: Workflow },
      { href: "/contacts", label: "Contacts", icon: Users },
    ],
  },
  {
    title: "Brand",
    items: [
      { href: "/brand", label: "Brand", icon: Palette },
      { href: "/guidelines", label: "Guidelines", icon: BookOpen },
      { href: "/templates", label: "Library", icon: ImageIcon },
    ],
  },
  {
    title: "Delivery",
    items: [{ href: "/sending", label: "Sending", icon: Send }],
  },
];

const SETTINGS: Item = { href: "/settings", label: "Settings", icon: SlidersVertical };

// How the product is running: services, the database, what is built. For the
// people who run Sendox, and not for a shop — the API names who they are.
const OPERATOR: Item[] = [
  { href: "/dev", label: "System", icon: Activity },
  { href: "/admin", label: "Operator", icon: Shield },
];

/** The rail, as the design draws it: the mark, the workspace you are in, the
 *  screens in three groups, and who you are at the foot.
 *
 *  The person sits at the bottom rather than in a bar across the top, which
 *  gives every page its full height and puts "sign out" beside the name it
 *  belongs to.
 */
export function Sidebar({ open, onClose }: { open: boolean; onClose: () => void }) {
  const pathname = usePathname();
  const { me, activeWorkspace, setActiveWorkspaceId, refresh } = useSession();
  const [switcherOpen, setSwitcherOpen] = useState(false);
  const [accountOpen, setAccountOpen] = useState(false);

  // How many messages are waiting on a person. The same list the Messages
  // screen reads, so the two cannot disagree.
  const workspaceId = activeWorkspace?.id;
  const { data: messages } = usePolledResource(
    () => (workspaceId ? getMessages(workspaceId) : Promise.resolve(null)),
    undefined,
    [workspaceId],
  );
  const waiting =
    messages?.messages.filter(
      (message) => message.status === "needs_review" && !message.send,
    ).length ?? 0;

  const role = activeWorkspace?.role;

  return (
    <>
      {/* Behind the drawer on a narrow screen: somewhere to tap to put it away. */}
      {open && (
        <button
          type="button"
          aria-label="Close menu"
          onClick={onClose}
          className="fixed inset-0 z-30 cursor-default bg-brand-deep/40 lg:hidden"
        />
      )}
    <aside
      className={`fixed inset-y-0 left-0 z-40 flex h-dvh w-[18.875rem] max-w-[85vw] shrink-0 flex-col gap-5 border-r border-sidebar-border bg-sidebar px-4 py-5 text-sidebar-foreground transition-transform duration-300 ease-out lg:sticky lg:top-0 lg:z-auto lg:h-screen lg:translate-x-0 ${
        open ? "translate-x-0 shadow-xl" : "-translate-x-full"
      }`}
    >
      <Link href="/" className="flex items-center gap-2.5 px-1.5">
        <span
          aria-hidden
          className="grid size-8 place-items-center rounded-[0.625rem] bg-primary text-[0.9375rem] font-bold text-primary-foreground"
        >
          S
        </span>
        <span className="text-[1.1875rem] font-bold tracking-[-0.02em] text-foreground">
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
            className="flex min-h-12 w-full cursor-pointer items-center gap-2.5 rounded-xl bg-surface-sunken px-2.5 py-2 text-left transition-colors duration-200 hover:bg-muted"
          >
            <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-foreground text-[0.6875rem] font-bold text-card">
              {initials(activeWorkspace?.name)}
            </span>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-[0.875rem] font-semibold text-foreground">
                {activeWorkspace?.name ?? "No workspace"}
              </span>
              <span className="block truncate text-xs text-muted-foreground">
                {[
                  activeWorkspace?.sandbox ? "trial" : null,
                  `${me.workspaces.length} ${me.workspaces.length === 1 ? "workspace" : "workspaces"}`,
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </span>
            </span>
            <ChevronDown className="size-4 shrink-0 text-muted-foreground" aria-hidden />
          </button>

          {switcherOpen && (
            // The one place a shadow is right: cards sit on the canvas and need
            // only a border, but this floats over the navigation beneath it and
            // has to read as a layer rather than as part of the rail.
            <div className="absolute inset-x-0 top-full z-20 mt-1.5 overflow-hidden rounded-xl border border-border bg-popover shadow-lg shadow-slate-900/10">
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
        {GROUPS.map((group, index) => (
          <div key={group.title ?? "main"} className={index > 0 ? "mt-5" : ""}>
            {group.title && (
              <p className="mb-1.5 px-3 text-[0.6875rem] font-semibold tracking-[0.08em] text-muted-foreground uppercase">
                {group.title}
              </p>
            )}
            <ul className="flex flex-col gap-0.5">
              {group.items.map((item) => (
                <li key={item.href}>
                  <NavLink
                    item={item}
                    pathname={pathname}
                    count={item.href === "/messages" ? waiting : 0}
                  />
                </li>
              ))}
            </ul>
          </div>
        ))}
      </nav>

      <div className="flex flex-col gap-0.5">
        <NavLink item={SETTINGS} pathname={pathname} />
        {/* Only for the addresses in PLATFORM_ADMINS. Hiding the links is a
            courtesy, not the control — the API answers 404 to everyone else
            whether or not they found the URL. */}
        {me?.platform_admin &&
          OPERATOR.map((item) => <NavLink key={item.href} item={item} pathname={pathname} />)}
      </div>

      {me && (
        <div className="relative border-t border-sidebar-border pt-3">
          <button
            type="button"
            onClick={() => setAccountOpen((open) => !open)}
            aria-expanded={accountOpen}
            className="flex min-h-12 w-full cursor-pointer items-center gap-2.5 rounded-xl px-2 py-1.5 text-left transition-colors duration-200 hover:bg-surface-sunken"
          >
            <span
              aria-hidden
              className="grid size-9 shrink-0 place-items-center rounded-full bg-primary-soft text-xs font-semibold text-primary-soft-foreground"
            >
              {userInitials(me.user.full_name, me.user.email)}
            </span>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-[0.875rem] font-semibold text-foreground">
                {me.user.full_name ?? me.user.email}
              </span>
              <span className="block truncate text-xs text-muted-foreground">
                {role ? `Merchant · ${role}` : me.user.email}
              </span>
            </span>
            <ChevronDown
              className={`size-4 shrink-0 text-muted-foreground transition-transform duration-200 ${accountOpen ? "rotate-180" : ""}`}
              aria-hidden
            />
          </button>

          {accountOpen && (
            <div className="absolute inset-x-0 bottom-full z-20 mb-1.5 overflow-hidden rounded-xl border border-border bg-popover shadow-lg shadow-slate-900/10">
              <p className="truncate border-b border-border px-3 py-2.5 text-xs text-muted-foreground">
                {me.user.email}
              </p>
              <button
                type="button"
                onClick={() => {
                  setAccountOpen(false);
                  void logout().then(refresh);
                }}
                className="flex w-full cursor-pointer items-center gap-2.5 px-3 py-2.5 text-left text-[0.8125rem] font-medium text-subtle-foreground transition-colors duration-200 hover:bg-surface-sunken hover:text-foreground"
              >
                <LogOut className="size-4" aria-hidden />
                Sign out
              </button>
            </div>
          )}
        </div>
      )}
    </aside>
    </>
  );
}

function NavLink({
  item,
  pathname,
  count = 0,
}: {
  item: Item;
  pathname: string;
  count?: number;
}) {
  const active = item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
  const Icon = item.icon;
  return (
    <Link
      href={item.href}
      aria-current={active ? "page" : undefined}
      className={`flex items-center gap-3 rounded-xl px-3 py-2.5 text-[0.9375rem] transition-colors duration-200 ${
        active
          ? "bg-primary-soft font-semibold text-foreground"
          : "font-medium text-sidebar-foreground hover:bg-surface-sunken"
      }`}
    >
      {/* The active screen is told by its tint and its weight together; the
          icon takes the brand colour so the eye finds it before the word. */}
      <Icon
        className={`size-[1.1875rem] shrink-0 transition-colors duration-200 ${
          active ? "text-primary-deep" : "text-subtle-foreground"
        }`}
        aria-hidden
        strokeWidth={1.9}
      />
      {item.label}
      {count > 0 && (
        <span
          className="tabular ml-auto grid h-5 min-w-5 place-items-center rounded-full bg-primary px-1.5 text-xs font-semibold text-primary-foreground"
          aria-label={`${count} waiting for review`}
        >
          {count}
        </span>
      )}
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

function userInitials(fullName: string | null | undefined, email: string): string {
  const source = fullName?.trim() || email;
  const words = source.split(/[\s.@_-]+/).filter(Boolean);
  if (words.length === 0) return "?";
  if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
  return (words[0][0] + words[1][0]).toUpperCase();
}
