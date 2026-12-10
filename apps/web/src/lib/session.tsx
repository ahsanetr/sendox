"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

import { ApiError, getMe, type Me, type MemberRole } from "@/lib/api";

const ACTIVE_WORKSPACE_KEY = "sendox.activeWorkspace";

type SessionState = {
  me: Me | null;
  loading: boolean;
  error: string | null;
  /** The API never answered, after the client had already retried. Distinct
   *  from being signed out, and the two must not look the same on screen. */
  unreachable: boolean;
  activeWorkspaceId: string | null;
  activeWorkspace: Me["workspaces"][number] | null;
  role: MemberRole | null;
  refresh: () => void;
  setActiveWorkspaceId: (id: string | null) => void;
};

const SessionContext = createContext<SessionState | null>(null);

/** Remembering the chosen workspace is a per-viewer convenience, so localStorage
 *  is the right home for it — and it must survive the storage being unavailable. */
function readStored(): string | null {
  try {
    return localStorage.getItem(ACTIVE_WORKSPACE_KEY);
  } catch {
    return null;
  }
}

function writeStored(id: string | null): void {
  try {
    if (id) localStorage.setItem(ACTIVE_WORKSPACE_KEY, id);
    else localStorage.removeItem(ACTIVE_WORKSPACE_KEY);
  } catch {
    /* private window or blocked site data; the app still works */
  }
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [unreachable, setUnreachable] = useState(false);
  const [activeWorkspaceId, setActive] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const next = await getMe();
      setMe(next);
      setError(null);
      setUnreachable(false);

      // Keep the remembered workspace only while it is still one of theirs.
      const stored = readStored();
      const valid = next.workspaces.find((w) => w.id === stored);
      setActive(valid?.id ?? next.workspaces[0]?.id ?? null);
    } catch (cause) {
      setMe(null);
      // Not being signed in is a state, not an error worth showing.
      setError(cause instanceof ApiError && cause.isUnauthenticated ? null : String(cause));
      // By the time this runs the client has already retried, so an unreachable
      // API here means genuinely unreachable rather than one dead socket.
      setUnreachable(cause instanceof ApiError && cause.isUnreachable);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const run = () => void load();
    const timer = setTimeout(run, 0);
    return () => clearTimeout(timer);
  }, [load]);

  const setActiveWorkspaceId = useCallback((id: string | null) => {
    setActive(id);
    writeStored(id);
  }, []);

  const value = useMemo<SessionState>(() => {
    const activeWorkspace =
      me?.workspaces.find((w) => w.id === activeWorkspaceId) ?? null;
    return {
      me,
      loading,
      error,
      unreachable,
      activeWorkspaceId,
      activeWorkspace,
      role: activeWorkspace?.role ?? null,
      refresh: () => void load(),
      setActiveWorkspaceId,
    };
  }, [me, loading, error, unreachable, activeWorkspaceId, load, setActiveWorkspaceId]);

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

/** Whether to show how the product works inside, not only what it did.
 *
 *  Token counts, prompts, model names, layout ids, timings: all true, and all
 *  noise to a shop owner, who needs to know what was made and whether it is
 *  right. They are kept for the people who run Sendox — the operator
 *  accounts the API names — and for nobody else, so the same screens serve
 *  both without a second set of pages to keep in step.
 */
export function useDeveloperView(): boolean {
  const context = useContext(SessionContext);
  return Boolean(context?.me?.platform_admin);
}

export function useSession(): SessionState {
  const context = useContext(SessionContext);
  if (!context) throw new Error("useSession must be used inside SessionProvider");
  return context;
}
