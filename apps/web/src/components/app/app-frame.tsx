"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { Menu } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";

import { takePendingInvite } from "@/lib/pending-invite";
import { useSession } from "@/lib/session";
import { Sidebar } from "@/components/app/sidebar";
import { SignInScreen } from "@/components/app/sign-in-screen";
import { UnreachableScreen } from "@/components/app/unreachable-screen";

/** The product chrome: a rail that stays put and a scrolling canvas beside it.
 *
 *  There is no bar across the top. The design puts the account at the foot of
 *  the rail, which gives every page its full height.
 *
 *  Signed-out visitors get the sign-in screen instead of an empty shell: a rail
 *  full of links you cannot use is worse than no rail.
 */
export function AppFrame({ children }: { children: ReactNode }) {
  const { me, loading, unreachable } = useSession();
  const pathname = usePathname();
  const router = useRouter();
  const [menuOpen, setMenuOpen] = useState(false);
  // Choosing a screen is the end of using the menu. Compared during render,
  // the way React asks for state that follows a prop.
  const [shownPath, setShownPath] = useState(pathname);
  if (shownPath !== pathname) {
    setShownPath(pathname);
    setMenuOpen(false);
  }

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
      {me && <Sidebar open={menuOpen} onClose={() => setMenuOpen(false)} />}
      <div className="flex min-w-0 flex-1 flex-col bg-canvas">
        {/* On a narrow screen the rail is a drawer, and this bar is how it is
            opened. On a wide one the rail is always there and the bar is not. */}
        {me && (
          <header className="sticky top-0 z-20 flex items-center gap-3 border-b border-border bg-card px-4 py-2.5 lg:hidden">
            <button
              type="button"
              onClick={() => setMenuOpen(true)}
              aria-label="Open menu"
              aria-expanded={menuOpen}
              className="grid size-11 cursor-pointer place-items-center rounded-lg text-subtle-foreground transition-colors duration-200 hover:bg-surface-sunken hover:text-foreground"
            >
              <Menu className="size-5" aria-hidden />
            </button>
            <Link href="/" className="flex items-center gap-2">
              <span
                aria-hidden
                className="grid size-7 place-items-center rounded-lg bg-primary text-[0.8125rem] font-bold text-primary-foreground"
              >
                S
              </span>
              <span className="text-base font-bold tracking-[-0.02em]">Sendox</span>
            </Link>
          </header>
        )}
        <main className="min-w-0 flex-1">
          {me ? (
            <div className="measure pb-16">{children}</div>
          ) : (
            // The System page signed out: no rail, no bar, so it carries its
            // own way back rather than stranding the reader on it.
            <div className="measure pb-16">
              <div className="px-4 sm:px-8 pt-6">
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
