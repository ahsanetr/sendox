"use client";

import { Check, MailCheck, Send } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { forgotPassword, login, register, verifyEmail } from "@/lib/api";
import { GoogleButton } from "@/components/app/google-button";
import { useSession } from "@/lib/session";

type Mode = "signin" | "signup" | "forgot";

/** The first screen, as the approved design draws it: an indigo field making
 *  the argument, and a white column holding the form.
 *
 *  The design's tabbed Sign in / Create account pair replaces the old link at
 *  the foot of the form — on a product nobody has an account for yet, which of
 *  the two you want is the first decision, not an afterthought.
 */
export function SignInScreen() {
  const { refresh } = useSession();
  const [mode, setMode] = useState<Mode>("signup");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [website, setWebsite] = useState("");
  const [pendingToken, setPendingToken] = useState<string | null>(null);
  // Set once an account is made. On the live site there is no token to hand
  // back, so without this the form simply sat there after "Create account"
  // and nothing said an email was on its way.
  const [registered, setRegistered] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [resetSent, setResetSent] = useState(false);

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      if (mode === "signup") {
        const created = await register({
          email,
          password,
          full_name: fullName || undefined,
          website: website.trim() || undefined,
        });
        setPendingToken(created.dev_verification_token);
        setRegistered(true);
      } else if (mode === "forgot") {
        await forgotPassword(email);
        // The endpoint answers identically whether or not the address exists,
        // so this says "if" rather than "we have sent". Claiming otherwise
        // would be a lie that also leaks who has an account.
        setResetSent(true);
      } else {
        await login(email, password);
        refresh();
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(false);
    }
  }

  async function confirm() {
    if (!pendingToken) return;
    setBusy(true);
    try {
      await verifyEmail(pendingToken);
      setPendingToken(null);
      setRegistered(false);
      refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(false);
    }
  }

  function switchTo(next: Mode) {
    setMode(next);
    setPendingToken(null);
    setRegistered(false);
    setError(null);
    setResetSent(false);
  }

  return (
    <div className="flex min-h-screen flex-wrap bg-card">
      <section
        aria-label="About Sendox"
        className="hidden flex-[1_1_26rem] flex-col gap-10 bg-brand-deep p-12 text-brand-deep-foreground lg:flex"
      >
        <div className="flex items-center gap-2.5">
          {/* The mark sits inside the dark panel, so an uncoloured icon
              inherits white — and white on matcha is 2.2:1. The ink is the
              only thing that reads on the action colour. */}
          <span className="grid size-[34px] place-items-center rounded-[0.5625rem] bg-primary">
            <Send
              className="size-[1.125rem] text-primary-foreground"
              strokeWidth={2.2}
              aria-hidden
            />
          </span>
          <span className="text-xl font-bold tracking-[-0.02em]">Sendox</span>
        </div>

        <div className="mt-auto flex max-w-[30rem] flex-col gap-4">
          <h1 className="text-[2.5rem] leading-[1.15] font-bold tracking-[-0.03em]">
            Your store’s marketing, planned and written by AI. Approved by you.
          </h1>
          <p className="text-base leading-relaxed text-brand-deep-muted">
            Give Sendox your website and it learns your voice, drafts the
            campaigns worth sending, and waits for your approval before
            anything goes out.
          </p>
        </div>

        <ul className="mb-auto flex max-w-[30rem] flex-col gap-3.5">
          {[
            "Learns your voice from your website and catalogue",
            "Shows you every source it learned from, in full",
            "Nothing is sent until you have approved it",
          ].map((line) => (
            <li key={line} className="flex items-start gap-3">
              {/* Matcha on the dark panel, with the ink check on it. The
                  disc was brand-deep-raised, which is a shade of the panel it
                  sits on — 1.3:1, so the tick read as a smudge. */}
              <span className="mt-px grid size-6 shrink-0 place-items-center rounded-full bg-primary">
                <Check
                  className="size-3.5 text-primary-foreground"
                  strokeWidth={3}
                  aria-hidden
                />
              </span>
              <span className="leading-relaxed text-brand-deep-muted">
                {line}
              </span>
            </li>
          ))}
        </ul>

        <p className="text-xs text-brand-deep-muted/70">
          Final year project · COMSATS University Islamabad ·{" "}
          <Link
            href="/progress"
            className="underline underline-offset-2 hover:text-brand-deep-foreground"
          >
            Progress
          </Link>
        </p>
      </section>

      <section
        aria-label="Account"
        className="flex flex-[1_1_30rem] items-center justify-center px-6 py-12 sm:px-12"
      >
        <div className="flex w-full max-w-[25rem] flex-col gap-[1.375rem]">
          {!registered && mode !== "forgot" && (
            <div
              role="tablist"
              aria-label="Account"
              className="flex gap-1 rounded-[0.625rem] bg-muted p-1"
            >
              {(
                [
                  ["signin", "Sign in"],
                  ["signup", "Create account"],
                ] as const
              ).map(([value, label]) => (
                <button
                  key={value}
                  type="button"
                  role="tab"
                  aria-selected={mode === value}
                  onClick={() => switchTo(value)}
                  className={`h-10 flex-1 cursor-pointer rounded-lg font-semibold transition-colors duration-200 ${
                    mode === value
                      ? "bg-card text-foreground"
                      : "text-subtle-foreground hover:text-foreground"
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
          )}

          {registered ? (
            <div className="flex flex-col items-start gap-4">
              <span className="grid size-12 place-items-center rounded-xl bg-primary-soft">
                <MailCheck
                  className="size-6 text-primary-soft-foreground"
                  aria-hidden
                />
              </span>
              <h2 className="text-2xl font-bold tracking-[-0.02em]">
                Check your inbox
              </h2>
              <p className="leading-relaxed text-subtle-foreground">
                Your account is created. We have sent a link to{" "}
                <span className="font-semibold text-foreground">{email}</span>.
                Open it to confirm your address and sign in. It can take a
                minute, and may land in spam.
              </p>
              {error && <ErrorNote>{error}</ErrorNote>}
              {/* Only where the API hands the link straight back, which it
                  does on a developer's machine and never on the live site. */}
              {pendingToken && (
                <button
                  type="button"
                  onClick={() => void confirm()}
                  disabled={busy}
                  className={PRIMARY}
                >
                  {busy ? "Confirming…" : "Confirm email address"}
                </button>
              )}
              <button
                type="button"
                onClick={() => switchTo("signin")}
                className="min-h-10 cursor-pointer font-medium text-subtle-foreground underline transition-colors hover:text-foreground"
              >
                Back to sign in
              </button>
            </div>
          ) : (
            <form
              className="flex flex-col gap-4"
              onSubmit={(event) => {
                event.preventDefault();
                void submit();
              }}
            >
              <div className="flex flex-col gap-1">
                <h2 className="text-2xl font-bold tracking-[-0.02em]">
                  {mode === "signup"
                    ? "Create your account"
                    : mode === "forgot"
                      ? "Reset your password"
                      : "Welcome back"}
                </h2>
                <p className="text-muted-foreground">
                  {mode === "signup"
                    ? "Tell us your website and Sendox starts learning your brand"
                    : mode === "forgot"
                      ? "We will email you a link to choose a new one."
                      : "Sign in to your workspace"}
                </p>
              </div>

              {error && <ErrorNote>{error}</ErrorNote>}

              {mode === "signup" && (
                <Labelled label="Full name" htmlFor="signin-name">
                  <input
                    id="signin-name"
                    autoComplete="name"
                    value={fullName}
                    onChange={(event) => setFullName(event.target.value)}
                    className={FIELD}
                  />
                </Labelled>
              )}

              <Labelled label="Work email" htmlFor="signin-email">
                <input
                  id="signin-email"
                  type="email"
                  required
                  autoComplete="email"
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                  className={FIELD}
                  placeholder="you@yourstore.com"
                />
              </Labelled>

              {mode !== "forgot" && (
                <Labelled
                  label="Password"
                  htmlFor="signin-password"
                  hint={
                    mode === "signup"
                      ? "At least 10 characters, mixed case, with a digit"
                      : undefined
                  }
                >
                  <input
                    id="signin-password"
                    type="password"
                    required
                    autoComplete={
                      mode === "signup" ? "new-password" : "current-password"
                    }
                    value={password}
                    onChange={(event) => setPassword(event.target.value)}
                    className={FIELD}
                  />
                </Labelled>
              )}

              {mode === "signup" && (
                <Labelled
                  label="Your website"
                  htmlFor="signin-website"
                  hint="Sendox reads it to learn your brand: its look, its voice and its products. Joining a teammate's workspace? Leave this empty."
                >
                  <input
                    id="signin-website"
                    // Text, not url: a url field refuses "yourstore.com"
                    // without https:// in front, which nobody types.
                    type="text"
                    inputMode="url"
                    autoComplete="url"
                    autoCapitalize="none"
                    spellCheck={false}
                    value={website}
                    onChange={(event) => setWebsite(event.target.value)}
                    className={FIELD}
                    placeholder="yourstore.com"
                  />
                </Labelled>
              )}

              {resetSent && (
                <p className="rounded-lg bg-primary-soft px-3.5 py-2.5 text-[0.8125rem] text-pretty text-primary-soft-foreground">
                  If that address has an account, a reset link is on its way.
                  Check your inbox, and your spam folder.
                </p>
              )}

              <button
                type="submit"
                disabled={busy}
                className={`mt-1 ${PRIMARY}`}
              >
                {busy
                  ? "Working…"
                  : mode === "signup"
                    ? "Create account"
                    : mode === "forgot"
                      ? "Email me a link"
                      : "Sign in"}
              </button>

              {mode !== "forgot" && (
                <GoogleButton
                  website={mode === "signup" ? website : undefined}
                  onSignedIn={refresh}
                  onError={setError}
                />
              )}

              <button
                type="button"
                onClick={() =>
                  switchTo(mode === "forgot" ? "signin" : "forgot")
                }
                className="cursor-pointer text-[0.8125rem] text-subtle-foreground underline underline-offset-2 transition-colors hover:text-foreground"
              >
                {mode === "forgot"
                  ? "Back to sign in"
                  : "Forgot your password?"}
              </button>
            </form>
          )}
        </div>
      </section>
    </div>
  );
}

const FIELD =
  "h-11 w-full rounded-lg border border-input bg-card px-3 outline-none transition placeholder:text-muted-foreground/70 focus:border-ring focus:ring-2 focus:ring-ring/25";

const PRIMARY =
  "h-12 w-full cursor-pointer rounded-lg bg-primary font-semibold text-primary-foreground transition-colors duration-200 hover:bg-primary-strong active:bg-primary-deep disabled:cursor-not-allowed disabled:opacity-50";

function ErrorNote({ children }: { children: React.ReactNode }) {
  return (
    <p className="rounded-lg bg-destructive-soft px-3.5 py-2.5 text-[0.8125rem] text-destructive-soft-foreground">
      {children}
    </p>
  );
}

function Labelled({
  label,
  htmlFor,
  hint,
  children,
}: {
  label: string;
  htmlFor: string;
  hint?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={htmlFor} className="font-medium">
        {label}
      </label>
      {children}
      {hint && <span className="text-xs text-muted-foreground">{hint}</span>}
    </div>
  );
}
