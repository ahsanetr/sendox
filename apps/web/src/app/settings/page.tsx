"use client";

import { useState } from "react";

import { AuthPanel } from "@/components/auth-panel";
import { SandboxPanel } from "@/components/app/sandbox-panel";
import { PillTabs } from "@/components/app/primitives";
import { useTeam, useWorkspaceFacts } from "@/components/settings/data";
import { SenderCard } from "@/components/settings/sender-card";
import { TeamCard, TeamTab } from "@/components/settings/team";
import {
  DeleteWorkspaceCard,
  WorkspaceDetailsCard,
  WorkspacesCard,
} from "@/components/workspace-panel";
import { useSession } from "@/lib/session";

type Tab = "workspace" | "team" | "sending" | "account";
const TABS: Tab[] = ["workspace", "team", "sending", "account"];

/** The tab is kept in the address, after the #. Saving a name reloads the
 *  session, which redraws the whole screen — without this a merchant who
 *  changed a role on Team would be dropped back on Workspace. */
function tabFromAddress(): Tab | null {
  if (typeof window === "undefined") return null;
  const named = window.location.hash.replace("#", "");
  return (TABS as string[]).includes(named) ? (named as Tab) : null;
}

export default function SettingsPage() {
  const { me, activeWorkspace, role } = useSession();
  const [chosen, setChosen] = useState<Tab>(() => tabFromAddress() ?? "workspace");
  const facts = useWorkspaceFacts(activeWorkspace);
  const team = useTeam(activeWorkspace?.id ?? null, role);

  if (!me) return <AuthPanel />;

  // With no workspace there is nothing to set but the account, and the way to
  // make a first workspace lives there too.
  const hasSender = facts.addressing !== null || facts.sending !== null;
  const tab: Tab = !activeWorkspace
    ? "account"
    : chosen === "sending" && facts.loaded && !hasSender
      ? "workspace"
      : chosen;

  const tabs: { id: Tab; label: string; count?: number }[] = activeWorkspace
    ? [
        { id: "workspace", label: "Workspace" },
        {
          id: "team",
          label: "Team",
          ...(team.members.length > 0 ? { count: team.members.length } : {}),
        },
        ...(hasSender ? [{ id: "sending" as const, label: "Sending" }] : []),
        { id: "account", label: "My account" },
      ]
    : [{ id: "account", label: "My account" }];

  function choose(next: Tab) {
    setChosen(next);
    try {
      window.history.replaceState(null, "", `#${next}`);
    } catch {
      /* the tab still changes; it just is not remembered */
    }
  }

  return (
    <div className="flex flex-col gap-5 px-4 pt-7 pb-10 sm:px-8">
      <header className="flex min-w-0 flex-col gap-1">
        <h1 className="text-[1.8125rem] font-bold tracking-[-0.03em]">Settings</h1>
        <p className="text-[0.875rem] text-pretty text-muted-foreground">
          {activeWorkspace
            ? `Your workspace, your team and how Sendox sends for ${activeWorkspace.name}.`
            : "Your account, and the workspaces you work in."}
        </p>
      </header>

      <PillTabs label="Settings" tabs={tabs} value={tab} onChange={choose} />

      {tab === "workspace" && activeWorkspace && (
        <div key={activeWorkspace.id} className="flex flex-col gap-5">
          <div className="grid items-start gap-5 lg:grid-cols-3">
            <div className="flex min-w-0 flex-col gap-5 lg:col-span-2">
              <WorkspaceDetailsCard workspace={activeWorkspace} facts={facts} />
              <SenderCard workspace={activeWorkspace} facts={facts} />
            </div>
            <div className="flex min-w-0 flex-col gap-5">
              <TeamCard team={team} />
            </div>
          </div>
          {role === "owner" && <DeleteWorkspaceCard workspace={activeWorkspace} />}
        </div>
      )}

      {tab === "team" && activeWorkspace && (
        <TeamTab key={activeWorkspace.id} workspace={activeWorkspace} team={team} />
      )}

      {tab === "sending" && activeWorkspace && (
        <div key={activeWorkspace.id} className="max-w-[52rem]">
          <SenderCard workspace={activeWorkspace} facts={facts} />
        </div>
      )}

      {tab === "account" && (
        <div className="flex max-w-[52rem] flex-col gap-5">
          <AuthPanel />
          <WorkspacesCard />
          <SandboxPanel />
        </div>
      )}
    </div>
  );
}
