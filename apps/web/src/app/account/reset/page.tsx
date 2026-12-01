"use client";

import { Suspense, useCallback, useState } from "react";
import { useSearchParams } from "next/navigation";
import Link from "next/link";

import { resetPassword } from "@/lib/api";

/** Where a password-reset link lands. See `../verify/page.tsx` for why this
 *  is its own route. */
export default function ResetPage() {
  return (
    <Suspense fallback={<Shell title="One moment" body="Reading the link…" />}>
      <ChoosePassword />
    </Suspense>
  );
}

function ChoosePassword() {
  const token = useSearchParams().get("token");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const submit = useCallback(async () => {
    if (!token) return;
    setBusy(true);
    setProblem(null);
    try {
      await resetPassword(token, password);
      setDone(true);
    } catch (cause) {
      setProblem(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(false);
    }
  }, [token, password]);

  if (!token) {
    return (
      <Shell
        title="Nothing to reset"
        body="This link is missing its token."
        cta
      />
    );
  }
  if (done) {
    return (
      <Shell
        title="Password changed"
        body="Sign in with your new password."
        cta
      />
    );
  }

  return (
    <Shell
      title="Choose a new password"
      body="At least 10 characters, mixed case, with a digit."
    >
      <form
        className="mt-4 flex flex-col gap-3"
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <label htmlFor="new-password" className="sr-only">
          New password
        </label>
        <input
          id="new-password"
          type="password"
          required
          autoComplete="new-password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          className="h-11 w-full rounded-lg border border-input bg-card px-3 outline-none transition focus:border-ring focus:ring-2 focus:ring-ring/25"
        />
        {problem && (
          <p className="rounded-lg bg-destructive-soft px-3.5 py-2.5 text-[0.8125rem] text-destructive-soft-foreground">
            {problem}
          </p>
        )}
        <button
          type="submit"
          disabled={busy || password.length < 10}
          className="h-12 w-full cursor-pointer rounded-lg bg-primary font-semibold text-primary-foreground transition-colors hover:bg-primary-strong disabled:cursor-not-allowed disabled:opacity-50"
        >
          {busy ? "Saving…" : "Set password"}
        </button>
      </form>
    </Shell>
  );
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
