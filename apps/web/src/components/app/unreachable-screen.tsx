"use client";

import { RefreshCw } from "lucide-react";
import { useState } from "react";

import { useSession } from "@/lib/session";

/** Shown only once the client has retried and still got nothing.
 *
 *  This exists because "the API is down" and "you are signed out" used to look
 *  identical: the shell fell through to the sign-in screen either way, so a
 *  dropped connection presented as a logout and invited someone to type
 *  credentials at a server that could not receive them.
 *
 *  The retry here is the manual counterpart to the automatic one in the API
 *  client. By the time this is on screen the automatic retries are spent, so
 *  the only honest thing left to offer is a button.
 */
export function UnreachableScreen() {
  const { refresh } = useSession();
  const [retrying, setRetrying] = useState(false);

  const retry = () => {
    setRetrying(true);
    refresh();
    // The provider flips `loading`, which unmounts this screen on success. The
    // timer only restores the button when the attempt fails and we stay put.
    setTimeout(() => setRetrying(false), 1200);
  };

  return (
    <div className="grid min-h-screen place-items-center px-6">
      <div className="w-full max-w-md text-center">
        <h1 className="text-xl font-semibold tracking-tight text-foreground">
          Cannot reach Sendox
        </h1>
        <p className="mt-2.5 text-sm leading-relaxed text-muted-foreground">
          We tried again and still could not connect. You are most likely
          still signed in. Check your internet connection and try again.
        </p>

        <button
          type="button"
          onClick={retry}
          disabled={retrying}
          className="mt-6 inline-flex min-h-11 cursor-pointer items-center gap-2 rounded-lg bg-primary px-4 text-sm font-medium text-primary-foreground transition-colors duration-200 hover:bg-primary/90 disabled:cursor-default disabled:opacity-60"
        >
          <RefreshCw
            className={`size-4 ${retrying ? "animate-spin" : ""}`}
            aria-hidden
          />
          {retrying ? "Retrying…" : "Retry"}
        </button>

      </div>
    </div>
  );
}
