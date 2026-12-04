"use client";

import { LogOut } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";

import { logout } from "@/lib/api";
import { takePendingInvite } from "@/lib/pending-invite";
import { useSession } from "@/lib/session";
import { Sidebar } from "@/components/app/sidebar";
import { SignInScreen } from "@/components/app/sign-in-screen";
import { UnreachableScreen } from "@/components/app/unreachable-screen";

/** The product chrome from the approved design: a white rail that stays put, a
 *  white top bar, and a scrolling canvas between them.
 *
 *  The design's top bar also carries a search field and a notifications bell.
 *  Neither has anything behind it yet — search spans contacts, campaigns and
 *  flows, two of which are later modules — and a control that does nothing is a
 *  worse first impression than an honest gap, so the bar carries only the
 *  account.
 *
 *  Signed-out visitors get the sign-in screen instead of an empty shell: a rail
 *  full of links you cannot use is worse than no rail.
 */
export function AppFrame({ children }: { children: ReactNode }) {
  const { me, loading, unreachable, refresh } = useSession();
  const pathname = usePathname();
  const router = useRouter();

  // Somebody who opened an invitation before signing in is sent back to it
  // the moment they are signed in. Without this they would land on Home with
  // the invitation still unaccepted, and have to go and find the email again.
  useEffect(() => {
    if (!me || pathname.startsWith("/account")) return;
    const token = takePendingInvite();
    if (token) router.replace(`/account/invite?token=${encodeURIComponent(token)}`);
  }, [me, pathname, router]);

  // Public pages, returned before the session is even consulted. /progress is
  // meant for people who have no account and never will — a supervisor, an
  // examiner — and the API behind `loading` is a laptop on a tunnel. Waiting
  // on it would show them "Loading…" for as long as the fetch takes to fail,
  // which is precisely when the page matters most.
  if (pathname === "/progress" || pathname.startsWith("/account")) {
    return <>{children}</>;
  }

  if (loading) {
    return (
      <div className="grid min-h-screen place-items-center">
        <p className="text-sm text-muted-foreground">Loading…</p>
      </div>
    );
  }

  // An unreachable API is not a logout. Asking for credentials that cannot be
  // delivered wastes the reader's time and hides the real problem, so this is
  // checked before the sign-in screen. /dev is exempt: diagnosing an API that
  // is down is the entire reason that page exists.
  if (!me && unreachable && pathname !== "/dev") {
    return <UnreachableScreen />;
  }

  // The system page is deliberately reachable without an account: it is how you
  // check whether the platform is up, which is most useful when it is not.
  if (!me && pathname !== "/dev") {
    return <SignInScreen />;
  }

  return (
    <div className="flex min-h-screen">
      {me && <Sidebar />}
      <div className="flex min-w-0 flex-1 flex-col bg-canvas">
        {me && (
          <header className="flex items-center gap-3 border-b border-border bg-card px-8 py-2.5">
            <span className="ml-auto flex items-center gap-2.5">
              <span className="hidden text-[0.8125rem] text-subtle-foreground sm:block">
                {me.user.full_name ?? me.user.email}
              </span>
              <span
                aria-hidden
                className="grid size-8 place-items-center rounded-full bg-primary-soft text-xs font-semibold text-primary-soft-foreground"
              >
                {userInitials(me.user.full_name, me.user.email)}
              </span>
              <button
                type="button"
                onClick={() => void logout().then(refresh)}
                aria-label="Sign out"
                title="Sign out"
                className="grid size-11 cursor-pointer place-items-center rounded-lg text-subtle-foreground transition-colors duration-200 hover:bg-surface-sunken hover:text-foreground"
              >
                <LogOut className="size-[1.125rem]" aria-hidden />
              </button>
            </span>
          </header>
        )}
        <main className="min-w-0 flex-1">
          {me ? (
            <div className="measure pb-16">{children}</div>
          ) : (
            // The System page signed out: no rail, no bar, so it carries its
            // own way back rather than stranding the reader on it.
            <div className="measure pb-16">
              <div className="px-8 pt-6">
                <Link href="/" className="prose-link text-[0.8125rem]">
                  ← Sendox
                </Link>
              </div>
              {children}
            </div>
          )}
        </main>
      </div>
    </div>
  );
}

function userInitials(
  fullName: string | null | undefined,
  email: string,
): string {
  const source = fullName?.trim() || email;
  const words = source.split(/[\s.@_-]+/).filter(Boolean);
  if (words.length === 0) return "?";
  if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
  return (words[0][0] + words[1][0]).toUpperCase();
}
