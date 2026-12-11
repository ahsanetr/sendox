"use client";

import { useCallback, useEffect, useState } from "react";

import {
  getAudit,
  getBrandProfile,
  getInvitations,
  getMembers,
  getSandboxProgress,
  getSending,
  getShopifyStatus,
  inviteMember,
  type Addressing,
  type AuditEntry,
  type Invitation,
  type Me,
  type Member,
  type MemberRole,
  type SendingOverview,
} from "@/lib/api";

import { canManage, messageOf } from "./parts";

type Workspace = Me["workspaces"][number];

/** What the settings screen reads about a workspace beyond its own row.
 *
 *  Each of these lives behind a different endpoint and any of them can fail on
 *  its own — a viewer may not read sending, a workspace may have no brand
 *  profile yet — so each lands as null rather than taking the screen with it.
 */
export type WorkspaceFacts = {
  loaded: boolean;
  /** How emails address customers: sender, language, currency. */
  addressing: Addressing | null;
  sending: SendingOverview | null;
  /** The shop this workspace is about: the address it was read from, or the
   *  connected Shopify store. Null when neither exists. */
  website: string | null;
  /** Whether a Shopify store is connected. */
  storeConnected: boolean;
  reload: () => Promise<void>;
};

export function useWorkspaceFacts(workspace: Workspace | null): WorkspaceFacts {
  const id = workspace?.id ?? null;
  const sandbox = Boolean(workspace?.sandbox);
  const [facts, setFacts] = useState<Omit<WorkspaceFacts, "reload"> & { id: string | null }>({
    id: null,
    loaded: false,
    addressing: null,
    sending: null,
    website: null,
    storeConnected: false,
  });

  const reload = useCallback(async () => {
    if (!id) return;
    const [profile, sending, progress, shopify] = await Promise.all([
      getBrandProfile(id).catch(() => null),
      getSending(id).catch(() => null),
      // Only a workspace added by URL has an address it was read from, and
      // only a real one can have a store connected.
      sandbox ? getSandboxProgress(id).catch(() => null) : null,
      sandbox ? null : getShopifyStatus(id).catch(() => null),
    ]);
    const store = shopify?.stores.find((s) => s.connected) ?? null;
    setFacts({
      id,
      loaded: true,
      addressing: profile?.addressing ?? null,
      sending,
      website: progress?.source_url ?? store?.shop_domain ?? null,
      storeConnected: store !== null,
    });
  }, [id, sandbox]);

  useEffect(() => {
    const timer = setTimeout(() => void reload(), 0);
    return () => clearTimeout(timer);
  }, [reload]);

  // Facts read for another workspace are not this one's: show nothing until
  // the new ones arrive rather than the last brand's sender for a moment.
  if (facts.id !== id) {
    return {
      loaded: false,
      addressing: null,
      sending: null,
      website: null,
      storeConnected: false,
      reload,
    };
  }
  return { ...facts, reload };
}

/** What the last invitation did, so "did that send?" has an answer on the
 *  screen: who it went to, whether it replaced an earlier one, and the link
 *  itself in case the email does not arrive. */
export type SentInvite = {
  email: string;
  role: MemberRole;
  resent: boolean;
  link: string | null;
  token: string | null;
};

export type Team = {
  members: Member[];
  invitations: Invitation[];
  audit: AuditEntry[] | null;
  busy: string | null;
  error: string | null;
  sent: SentInvite | null;
  clearSent: () => void;
  /** Run one change, then read the team again. */
  run: (label: string, action: () => Promise<unknown>) => Promise<boolean>;
  invite: (email: string, role: MemberRole) => Promise<boolean>;
};

export function useTeam(workspaceId: string | null, role: MemberRole | null): Team {
  const [members, setMembers] = useState<Member[]>([]);
  const [invitations, setInvitations] = useState<Invitation[]>([]);
  const [audit, setAudit] = useState<AuditEntry[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sent, setSent] = useState<SentInvite | null>(null);

  const load = useCallback(async () => {
    if (!workspaceId) {
      setMembers([]);
      setInvitations([]);
      setAudit(null);
      return;
    }
    try {
      setMembers(await getMembers(workspaceId));
      // Invitations and the activity log are admin-only; asking as a viewer
      // would just produce a 403 the user did not cause.
      if (canManage(role)) {
        setInvitations(await getInvitations(workspaceId));
        setAudit(await getAudit(workspaceId));
      } else {
        setInvitations([]);
        setAudit(null);
      }
    } catch (cause) {
      setError(messageOf(cause));
    }
  }, [workspaceId, role]);

  useEffect(() => {
    // Deferred a tick so the effect never sets state in its synchronous phase.
    const timer = setTimeout(() => {
      setError(null);
      setSent(null);
      void load();
    }, 0);
    return () => clearTimeout(timer);
  }, [load]);

  const run = useCallback(
    async (label: string, action: () => Promise<unknown>) => {
      setBusy(label);
      setError(null);
      try {
        await action();
        await load();
        return true;
      } catch (cause) {
        setError(messageOf(cause));
        return false;
      } finally {
        setBusy(null);
      }
    },
    [load],
  );

  /** One path for the form and for "Send again", so both report the same way. */
  const invite = useCallback(
    (email: string, as: MemberRole) => {
      if (!workspaceId) return Promise.resolve(false);
      return run("invite", async () => {
        const created = await inviteMember(workspaceId, email, as);
        setSent({
          email: created.invitation.email,
          role: created.invitation.role,
          resent: created.resent ?? false,
          link: created.invite_link ?? null,
          token: created.dev_invitation_token,
        });
      });
    },
    [workspaceId, run],
  );

  return {
    members,
    invitations,
    audit,
    busy,
    error,
    sent,
    clearSent: () => setSent(null),
    run,
    invite,
  };
}
