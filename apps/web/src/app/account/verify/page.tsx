"use client";

import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import Link from "next/link";

import { verifyEmail } from "@/lib/api";
import { usePolledResource } from "@/lib/use-polled-resource";

/** Where a confirmation link lands.
 *
 *  Its own route rather than a mode of the sign-in screen: an emailed link is
 *  opened by somebody who is not signed in, often on another device and often
 *  days later. The path is the one the verification email has always built —
 *  `/account/verify?token=…` — which until now went nowhere, so every token
 *  this product minted had no page that could consume it.
 */
export default function VerifyPage() {
  return (
    <Suspense fallback={<Shell title="One moment" body="Reading the link…" />}>
      <Confirm />
    </Suspense>
  );
}

function Confirm() {
  const token = useSearchParams().get("token");
  // Through the polling hook so the request is not a setState inside an
  // effect, and so a slow API shows "confirming" rather than a blank page.
  const { data, error, loading } = usePolledResource(
    () => (token ? verifyEmail(token) : Promise.reject(new Error("no token"))),
    undefined,
    [token],
  );

  if (!token) {
    return (
      <Shell
        title="Nothing to confirm"
        body="This link is missing its token."
      />
    );
  }
  if (loading) return <Shell title="Confirming…" body="Checking the link." />;
  if (error || !data) {
    return (
      <Shell
        title="That link did not work"
        body="It may have been used already, or expired. Sign in and ask for a new one."
        cta
      />
    );
  }
  return <Shell title="Address confirmed" body="Your account is ready." cta />;
}

function Shell({
  title,
  body,
  cta,
  children,
}: {
  title: string;
  body: string;
  cta?: boolean;
  children?: React.ReactNode;
}) {
  return (
    <main className="grid min-h-screen place-items-center px-6 py-16">
      <div className="w-full max-w-[25rem]">
        <h1 className="text-2xl font-bold tracking-[-0.02em] text-balance">
          {title}
        </h1>
        <p className="mt-2 leading-relaxed text-pretty text-subtle-foreground">
          {body}
        </p>
        {children}
        {cta && (
          <Link
            href="/"
            className="mt-5 grid h-12 w-full place-items-center rounded-lg bg-primary font-semibold text-primary-foreground transition-colors hover:bg-primary-strong"
          >
            Sign in
          </Link>
        )}
      </div>
    </main>
  );
}
