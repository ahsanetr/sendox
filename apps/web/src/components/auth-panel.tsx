"use client";

import { LogOut } from "lucide-react";
import { useState } from "react";

import { login, logout, register, verifyEmail } from "@/lib/api";
import { useSession } from "@/lib/session";
import { Button as AppButton, Pill } from "@/components/app/primitives";
import { Button, Card, ErrorNote, Field, Note, inputClass } from "@/components/dev-ui";
import { Avatar, SettingsCard } from "@/components/settings/parts";

type Mode = "login" | "register";

export function AuthPanel() {
  const { me, loading, refresh } = useSession();
  const [mode, setMode] = useState<Mode>("register");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [workspaceName, setWorkspaceName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pendingToken, setPendingToken] = useState<string | null>(null);

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      if (mode === "register") {
        const created = await register({
          email,
          password,
          full_name: fullName || undefined,
          workspace_name: workspaceName || undefined,
        });
        // Development builds return the token so there is no need for a mail
        // server; production returns null and this stays hidden.
        setPendingToken(created.dev_verification_token);
        if (!created.dev_verification_token) {
          setError(null);
        }
      } else {
        await login(email, password);
        setPassword("");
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
    setError(null);
    try {
      await verifyEmail(pendingToken);
      setPendingToken(null);
      setPassword("");
      refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(false);
    }
  }

  if (loading) {
    return (
      <Card title="Account">
        <p className="text-xs text-muted-foreground">Checking your session…</p>
      </Card>
    );
  }

  if (me) {
    const shownName = me.user.full_name ?? me.user.email;
    return (
      <SettingsCard
        title="Your account"
        caption="The person signed in here. This is yours, whichever workspace you are working in."
      >
        <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-3 rounded-xl border border-border px-3 py-2.5">
          <Avatar name={shownName} />
          <span className="min-w-0 flex-1">
            <span className="block truncate text-[0.875rem] font-semibold">{shownName}</span>
            {me.user.full_name && (
              <span className="block truncate text-xs text-muted-foreground">
                {me.user.email}
              </span>
            )}
          </span>
          <Pill tone="neutral">
            {me.user.email_verified ? "email confirmed" : "email not confirmed"}
          </Pill>
        </div>

        <dl className="grid gap-4 sm:grid-cols-3">
          {[
            ["Name", me.user.full_name ?? "Not given"],
            ["Member since", new Date(me.user.created_at).toLocaleDateString()],
            ["Workspaces", String(me.workspaces.length)],
          ].map(([label, value]) => (
            <div key={label} className="min-w-0">
              <dt className="text-xs text-muted-foreground">{label}</dt>
              <dd className="mt-0.5 truncate text-[0.875rem] font-medium">{value}</dd>
            </div>
          ))}
        </dl>

        <div className="flex justify-end">
          <AppButton
            variant="quiet"
            onClick={() => {
              void logout().then(refresh);
            }}
          >
            <span className="flex items-center gap-2">
              <LogOut className="size-4" aria-hidden />
              Sign out
            </span>
          </AppButton>
        </div>
      </SettingsCard>
    );
  }

  return (
    <Card
      title={mode === "register" ? "Create an account" : "Sign in"}
      subtitle="Use the email address you signed up with."
      action={
        <Button onClick={() => setMode(mode === "register" ? "login" : "register")}>
          {mode === "register" ? "I have an account" : "Create one instead"}
        </Button>
      }
    >
      {error && <ErrorNote>{error}</ErrorNote>}

      {pendingToken && (
        <div className="mb-3 flex flex-col gap-2">
          <Note>
            Your account is created. Confirm your email address to finish.
          </Note>
          <div>
            <Button onClick={() => void confirm()} disabled={busy}>
              {busy ? "Confirming…" : "Confirm email address"}
            </Button>
          </div>
        </div>
      )}

      {!pendingToken && (
        <form
          className="flex flex-col gap-3"
          onSubmit={(event) => {
            event.preventDefault();
            void submit();
          }}
        >
          <Field label="Email">
            <input
              id="auth-email"
              type="email"
              required
              autoComplete="email"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              className={inputClass}
              placeholder="you@example.com"
            />
          </Field>

          <Field
            label="Password"
            hint={
              mode === "register"
                ? "At least 10 characters, mixed case, and a digit."
                : undefined
            }
          >
            <input
              id="auth-password"
              type="password"
              required
              autoComplete={mode === "register" ? "new-password" : "current-password"}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              className={inputClass}
            />
          </Field>

          {mode === "register" && (
            <>
              <Field label="Your name">
                <input
                  id="auth-name"
                  value={fullName}
                  onChange={(event) => setFullName(event.target.value)}
                  className={inputClass}
                  placeholder="Ahsan Ali"
                />
              </Field>
              <Field label="First workspace" hint="Optional — you can create one later.">
                <input
                  id="auth-workspace"
                  value={workspaceName}
                  onChange={(event) => setWorkspaceName(event.target.value)}
                  className={inputClass}
                  placeholder="Northwind Supply"
                />
              </Field>
            </>
          )}

          <div>
            <Button onClick={() => void submit()} disabled={busy}>
              {busy ? "Working…" : mode === "register" ? "Create account" : "Sign in"}
            </Button>
          </div>
        </form>
      )}
    </Card>
  );
}
