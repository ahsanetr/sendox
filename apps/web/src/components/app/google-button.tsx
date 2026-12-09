"use client";

import { useEffect, useRef, useState } from "react";

import { getGoogleSignIn, googleSignIn } from "@/lib/api";

/** "Continue with Google", drawn by Google.
 *
 *  Google's own script draws the button, which is their rule rather than our
 *  taste: it is how the person can tell the button is the real one, and it is
 *  the only button allowed to hand back a signed identity. We give it a place
 *  to draw and take the result to our API, which checks it with Google before
 *  believing a word of it.
 *
 *  Nothing is shown until the API says Google sign-in is set up. A button
 *  that cannot work is worse than no button: it is the first thing a new
 *  person would press.
 */

const SCRIPT = "https://accounts.google.com/gsi/client";

type GoogleId = {
  initialize: (options: {
    client_id: string;
    callback: (response: { credential?: string }) => void;
  }) => void;
  renderButton: (element: HTMLElement, options: Record<string, string | number>) => void;
};

declare global {
  interface Window {
    google?: { accounts?: { id?: GoogleId } };
  }
}

/** Load Google's script once, however many buttons ask for it. */
let loading: Promise<void> | null = null;
function loadScript(): Promise<void> {
  if (window.google?.accounts?.id) return Promise.resolve();
  if (!loading) {
    loading = new Promise<void>((resolve, reject) => {
      const tag = document.createElement("script");
      tag.src = SCRIPT;
      tag.async = true;
      tag.onload = () => resolve();
      tag.onerror = () => {
        loading = null;
        reject(new Error("Google could not be reached"));
      };
      document.head.appendChild(tag);
    });
  }
  return loading;
}

export function GoogleButton({
  website,
  onSignedIn,
  onError,
}: {
  /** What is in the website field, if the form has one: used only when this
   *  turns out to be a new account. Read at the moment of the click. */
  website?: string;
  onSignedIn: () => void;
  onError: (message: string) => void;
}) {
  const slot = useRef<HTMLDivElement>(null);
  const [clientId, setClientId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // The newest values, without redrawing Google's button every keystroke.
  const latest = useRef({ website, onSignedIn, onError });
  useEffect(() => {
    latest.current = { website, onSignedIn, onError };
  });

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const config = await getGoogleSignIn();
        if (!cancelled) setClientId(config.client_id);
      } catch {
        // No answer means no button; signing in with a password still works.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!clientId) return;
    let cancelled = false;
    void (async () => {
      try {
        await loadScript();
      } catch {
        return;
      }
      const google = window.google?.accounts?.id;
      const element = slot.current;
      if (cancelled || !google || !element) return;

      google.initialize({
        client_id: clientId,
        callback: (response) => {
          if (!response.credential) {
            latest.current.onError("Google did not finish signing you in. Try again.");
            return;
          }
          setBusy(true);
          googleSignIn(response.credential, latest.current.website?.trim() || undefined)
            .then(() => latest.current.onSignedIn())
            .catch((cause: unknown) =>
              latest.current.onError(cause instanceof Error ? cause.message : String(cause)),
            )
            .finally(() => setBusy(false));
        },
      });
      element.replaceChildren();
      google.renderButton(element, {
        type: "standard",
        theme: "outline",
        size: "large",
        shape: "rectangular",
        text: "continue_with",
        logo_alignment: "center",
        // Google takes a pixel width between 200 and 400, not a percentage.
        width: Math.max(200, Math.min(400, Math.round(element.clientWidth))),
      });
    })();
    return () => {
      cancelled = true;
    };
  }, [clientId]);

  if (!clientId) return null;

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center gap-3 text-xs text-muted-foreground" aria-hidden>
        <span className="h-px flex-1 bg-border" />
        or
        <span className="h-px flex-1 bg-border" />
      </div>
      <div
        ref={slot}
        className={`flex min-h-11 w-full justify-center ${busy ? "pointer-events-none opacity-50" : ""}`}
      />
      <p role="status" aria-live="polite" className="sr-only">
        {busy ? "Signing you in with Google…" : ""}
      </p>
    </div>
  );
}
