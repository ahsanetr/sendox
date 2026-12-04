"use client";

import { Suspense, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";

import { acceptInvitation, logout, previewInvitation } from "@/lib/api";
import { PENDING_INVITE_KEY } from "@/lib/pending-invite";
import { useSession } from "@/lib/session";
import { usePolledResource } from "@/lib/use-polled-resource";

/** Where an invitation link lands.
 *
 *  The invitation email has always linked to `/account/invite?token=…`, and
 *  there was no such page: every invitation sent ended on a 404, and the only
 *  way in was to paste the token into a box in Settings — which nobody
 *  receiving an email would know to do.
 *
 *  The person opening this is in one of three states, and the page has to be
 *  right for each without making them work out which they are:
 *
 *  - signed in as the invited address: one button, and they are in;
 *  - signed in as somebody else: say so, and offer to switch;
 *  - not signed in, possibly with no account yet: say which address to use,
 *    send them to sign in or sign up, and bring them back here afterwards
 *    without making them find the email again.
 */

const ROLE: Record<string, string> = {
  owner: "an owner",
  admin: "an admin",
  editor: "an editor",
  viewer: "a viewer",
};

/** What each role can do, in a sentence, so "editor" is not a guess. */
const ROLE_MEANS: Record<string, string> = {
  owner: "You will be able to do everything, including managing the team.",
  admin: "You will be able to approve and send emails and manage the team.",
  editor: "You will be able to write and design emails, and change the brand's settings.",
  viewer: "You will be able to see everything, without changing anything.",
};

export default function InvitePage() {
  return (
    <Suspense fallback={<Shell title="One moment" body="Reading the link…" />}>
      <Invite />
    </Suspense>
  );
}

function Invite() {
  const token = useSearchParams().get("token");
  const router = useRouter();
  const { me, loading: sessionLoading, refresh, setActiveWorkspaceId } = useSession();

  const { data, error, loading } = usePolledResource(
    () => (token ? previewInvitation(token) : Promise.reject(new Error("no token"))),
    undefined,
    [token],
  );
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  if (!token) {
    return (
      <Shell
        title="Nothing to accept"
        body="This link is missing its invitation code. Open the link in the invitation email again, or ask whoever invited you to send a new one."
      />
    );
  }
  if (loading || sessionLoading) {
    return <Shell title="Checking your invitation…" body="This takes a moment." />;
  }
  if (error || !data) {
    return (
      <Shell
        title="This invitation can no longer be used"
        body="It may have expired, been used already, or been withdrawn. Ask whoever invited you to send a new one — it takes them a few seconds."
        home
      />
    );
  }

  const workspace = data.workspace ?? "a workspace";
  const role = ROLE[data.role] ?? data.role;
  const expires = new Date(data.expires_at).toLocaleDateString(undefined, {
    day: "numeric",
    month: "long",
  });

  async function accept() {
    if (!token) return;
    setBusy(true);
    setProblem(null);
    try {
      const joined = await acceptInvitation(token);
      setActiveWorkspaceId(joined.workspace.id);
      refresh();
      router.replace("/");
    } catch (reason: unknown) {
      setProblem(reason instanceof Error ? reason.message : String(reason));
      setBusy(false);
    }
  }

  // Signed in as the person it was sent to.
  if (me && me.user.email.toLowerCase() === data.email.toLowerCase()) {
    return (
      <Shell
        title={`Join ${workspace} on Sendox`}
        body={`You have been invited as ${role}. ${ROLE_MEANS[data.role] ?? ""}`}
      >
        {problem && <Problem>{problem}</Problem>}
        <button
          type="button"
          disabled={busy}
          onClick={() => void accept()}
          className="mt-5 grid h-12 w-full cursor-pointer place-items-center rounded-lg bg-primary font-semibold text-primary-foreground transition-colors hover:bg-primary-strong disabled:cursor-not-allowed disabled:opacity-50"
        >
          {busy ? "Joining…" : `Join ${workspace}`}
        </button>
        <p className="mt-3 text-sm text-muted-foreground">
          Signed in as {me.user.email}. This invitation is good until {expires}.
        </p>
      </Shell>
    );
  }

  // Signed in, but as somebody else. An invitation only works for the
  // address it was sent to, so joining is not offered here at all.
  if (me) {
    return (
      <Shell
        title="This invitation is for a different account"
        body={`It was sent to ${data.email}, and you are signed in as ${me.user.email}. Sign out, then open this link again and sign in as ${data.email}.`}
      >
        {problem && <Problem>{problem}</Problem>}
        <button
          type="button"
          disabled={busy}
          onClick={() => {
            setBusy(true);
            // Remembered across the sign-out so signing in as the right
            // person brings them straight back here.
            rememberInvite(token);
            void logout()
              .then(refresh)
              .catch((reason: unknown) =>
                setProblem(reason instanceof Error ? reason.message : String(reason)),
              )
              .finally(() => setBusy(false));
          }}
          className="mt-5 grid h-12 w-full cursor-pointer place-items-center rounded-lg border border-input bg-card font-semibold transition-colors hover:bg-surface-sunken disabled:cursor-not-allowed disabled:opacity-50"
        >
          {busy ? "Signing out…" : `Sign out of ${me.user.email}`}
        </button>
      </Shell>
    );
  }

  // Not signed in. They may have an account or not; both paths start at the
  // same screen, and both end back here.
  return (
    <Shell
      title={`You're invited to ${workspace}`}
      body={`You have been invited to join ${workspace} on Sendox as ${role}. ${ROLE_MEANS[data.role] ?? ""}`}
    >
      <ol className="mt-5 flex flex-col gap-2 text-sm leading-relaxed text-subtle-foreground">
        <li>
          <span className="font-semibold text-foreground">1.</span> Sign in, or create an
          account, with <span className="font-semibold text-foreground">{data.email}</span>.
          The invitation only works for that address.
        </li>
        <li>
          <span className="font-semibold text-foreground">2.</span> You will be brought back
          here to join. If you create a new account, confirm your email first.
        </li>
      </ol>
      <Link
        href="/"
        onClick={() => rememberInvite(token)}
        className="mt-5 grid h-12 w-full place-items-center rounded-lg bg-primary font-semibold text-primary-foreground transition-colors hover:bg-primary-strong"
      >
        Sign in or create an account
      </Link>
      <p className="mt-3 text-sm text-muted-foreground">
        This invitation is good until {expires}.
      </p>
    </Shell>
  );
}

/** Keep the invitation across a sign-in, a sign-up or an email confirmation.
 *
 *  Safe to keep in the browser: an invitation code works only for the
 *  address it was sent to, and only once. */
function rememberInvite(token: string) {
  try {
    localStorage.setItem(PENDING_INVITE_KEY, token);
  } catch {
    /* private window or blocked storage: they can reopen the email's link */
  }
}

function Problem({ children }: { children: React.ReactNode }) {
  return (
    <p
      role="alert"
      className="mt-4 rounded-lg bg-destructive-soft px-3 py-2.5 text-sm text-destructive-soft-foreground"
    >
      {children}
    </p>
  );
}

function Shell({
  title,
  body,
  home,
  children,
}: {
  title: string;
  body: string;
  home?: boolean;
  children?: React.ReactNode;
}) {
  return (
    <main className="grid min-h-screen place-items-center px-6 py-16">
      <div className="w-full max-w-[26rem]">
        <h1 className="text-2xl font-bold tracking-[-0.02em] text-balance">{title}</h1>
        <p className="mt-2 leading-relaxed text-pretty text-subtle-foreground">{body}</p>
        {children}
        {home && (
          <Link
            href="/"
            className="mt-5 grid h-12 w-full place-items-center rounded-lg border border-input bg-card font-semibold transition-colors hover:bg-surface-sunken"
          >
            Go to Sendox
          </Link>
        )}
      </div>
    </main>
  );
}
