"use client";

import { useCallback, useEffect, useState } from "react";

import {
  acceptInvitation,
  createWorkspace,
  getAudit,
  getInvitations,
  getMembers,
  inviteMember,
  removeMember,
  setMemberRole,
  updateWorkspace,
  withdrawInvitation,
  type AuditEntry,
  type Invitation,
  deleteWorkspace,
  type Me,
  type Member,
  type MemberRole,
} from "@/lib/api";
import { useDeveloperView, useSession } from "@/lib/session";
import {
  Button,
  Card,
  ErrorNote,
  Field,
  Note,
  RoleBadge,
  inputClass,
  selectClass,
} from "@/components/dev-ui";

const ASSIGNABLE: MemberRole[] = ["viewer", "editor", "admin", "owner"];

const RANK: Record<MemberRole, number> = {
  viewer: 0,
  editor: 1,
  admin: 2,
  owner: 3,
};

function canManageMembers(role: MemberRole | null): boolean {
  return role !== null && RANK[role] >= RANK.admin;
}

export function WorkspacePanel() {
  const {
    me,
    activeWorkspace,
    activeWorkspaceId,
    setActiveWorkspaceId,
    role,
    refresh,
  } = useSession();
  const developer = useDeveloperView();

  const [members, setMembers] = useState<Member[]>([]);
  const [invitations, setInvitations] = useState<Invitation[]>([]);
  const [audit, setAudit] = useState<AuditEntry[] | null>(null);
  const [newName, setNewName] = useState("");
  const [renameTo, setRenameTo] = useState("");
  const [timezoneTo, setTimezoneTo] = useState("");
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<MemberRole>("viewer");
  // What the last invitation did, so "did that send?" has an answer on the
  // screen: who it went to, whether it replaced an earlier one, and the link
  // itself in case the email does not arrive.
  const [sent, setSent] = useState<{
    email: string;
    resent: boolean;
    link: string | null;
    token: string | null;
  } | null>(null);
  const [copied, setCopied] = useState(false);
  const [joinToken, setJoinToken] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadDetail = useCallback(
    async (workspaceId: string, currentRole: MemberRole | null) => {
      setError(null);
      try {
        setMembers(await getMembers(workspaceId));
        // Invitations and the audit log are admin-only; asking as a viewer would
        // just produce a 403 the user did not cause.
        if (canManageMembers(currentRole)) {
          setInvitations(await getInvitations(workspaceId));
          setAudit(await getAudit(workspaceId));
        } else {
          setInvitations([]);
          setAudit(null);
        }
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : String(cause));
      }
    },
    [],
  );

  useEffect(() => {
    const id = activeWorkspaceId;
    const currentRole = role;
    // Deferred to the next tick so the effect itself never calls setState during
    // its synchronous phase, which is what react-hooks/set-state-in-effect guards.
    const timer = setTimeout(() => {
      if (!id) {
        setMembers([]);
        setInvitations([]);
        setAudit(null);
        return;
      }
      void loadDetail(id, currentRole);
    }, 0);
    return () => clearTimeout(timer);
  }, [activeWorkspaceId, role, loadDetail]);

  async function run(label: string, action: () => Promise<unknown>) {
    setBusy(label);
    setError(null);
    try {
      await action();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  }

  /** One path for the form and for "Send again", so both report the same way. */
  async function sendInvite(email: string, as: MemberRole) {
    if (!activeWorkspace) return;
    const workspaceId = activeWorkspace.id;
    await run("invite", async () => {
      const created = await inviteMember(workspaceId, email, as);
      setSent({
        email: created.invitation.email,
        resent: created.resent ?? false,
        link: created.invite_link ?? null,
        token: created.dev_invitation_token,
      });
      setCopied(false);
      setInviteEmail("");
      await loadDetail(workspaceId, role);
    });
  }

  if (!me) {
    return (
      <Card title="Workspaces">
        <p className="text-xs text-muted-foreground">
          Sign in to create and manage workspaces.
        </p>
      </Card>
    );
  }

  const manage = canManageMembers(role);

  return (
    <>
      <Card
        title="Workspaces"
        subtitle="Each workspace is one brand, kept separate from the others."
      >
        {error && <ErrorNote>{error}</ErrorNote>}

        {me.workspaces.length === 0 ? (
          <Note>No workspaces yet. Create one below to get started.</Note>
        ) : (
          <ul className="flex flex-col gap-1.5">
            {me.workspaces.map((workspace) => {
              const selected = workspace.id === activeWorkspaceId;
              return (
                <li key={workspace.id}>
                  <button
                    type="button"
                    onClick={() => setActiveWorkspaceId(workspace.id)}
                    aria-pressed={selected}
                    className={`flex w-full flex-wrap items-center gap-2 rounded-lg border px-3 py-2 text-left transition ${
                      selected
                        ? "border-primary"
                        : "border-border hover:border-muted-foreground/40"
                    }`}
                  >
                    <span className="text-sm font-medium">
                      {workspace.name}
                    </span>
                    <span className="font-mono text-xs text-muted-foreground">
                      {workspace.slug}
                    </span>
                    <span className="ml-auto flex items-center gap-2">
                      <span className="font-mono text-xs text-muted-foreground/70">
                        {workspace.timezone}
                      </span>
                      <RoleBadge role={workspace.role} />
                    </span>
                  </button>
                  {workspace.role === "owner" && (
                    <DeleteWorkspace
                      workspace={workspace}
                      onDone={() => {
                        if (selected) setActiveWorkspaceId(null);
                        refresh();
                      }}
                    />
                  )}
                </li>
              );
            })}
          </ul>
        )}

        <form
          className="mt-4 flex flex-wrap items-end gap-2 border-t border-border pt-4"
          onSubmit={(event) => {
            event.preventDefault();
            void run("create", async () => {
              const created = await createWorkspace(newName);
              setNewName("");
              refresh();
              setActiveWorkspaceId(created.id);
            });
          }}
        >
          <div className="min-w-48 flex-1">
            <Field label="New workspace">
              <input
                id="workspace-new"
                required
                minLength={2}
                value={newName}
                onChange={(event) => setNewName(event.target.value)}
                className={inputClass}
                placeholder="Second Brand"
              />
            </Field>
          </div>
          <Button
            onClick={() =>
              void run("create", async () => {
                const created = await createWorkspace(newName);
                setNewName("");
                refresh();
                setActiveWorkspaceId(created.id);
              })
            }
            disabled={busy !== null || newName.trim().length < 2}
          >
            {busy === "create" ? "Creating…" : "Create"}
          </Button>
        </form>

        <form
          className="mt-3 flex flex-wrap items-end gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            void run("join", async () => {
              const joined = await acceptInvitation(joinToken.trim());
              setJoinToken("");
              refresh();
              setActiveWorkspaceId(joined.workspace.id);
            });
          }}
        >
          <div className="min-w-48 flex-1">
            <Field
              label="Join with an invitation code"
              hint="Paste the code from your invitation. It only works for the address it was sent to."
            >
              <input
                id="workspace-join"
                value={joinToken}
                onChange={(event) => setJoinToken(event.target.value)}
                className={inputClass}
                placeholder="code from the invitation email"
              />
            </Field>
          </div>
          <Button
            onClick={() =>
              void run("join", async () => {
                const joined = await acceptInvitation(joinToken.trim());
                setJoinToken("");
                refresh();
                setActiveWorkspaceId(joined.workspace.id);
              })
            }
            disabled={busy !== null || joinToken.trim().length < 10}
          >
            {busy === "join" ? "Joining…" : "Join"}
          </Button>
        </form>
      </Card>

      {activeWorkspace && (
        <Card
          title="Workspace settings"
          subtitle={
            manage
              ? "Name and timezone. Changes are written to the activity log."
              : "Only owners and admins can change these."
          }
        >
          <form
            className="flex flex-wrap items-end gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              void run("rename", async () => {
                await updateWorkspace(activeWorkspace.id, {
                  name: renameTo.trim() || undefined,
                  timezone: timezoneTo.trim() || undefined,
                });
                setRenameTo("");
                setTimezoneTo("");
                refresh();
                await loadDetail(activeWorkspace.id, role);
              });
            }}
          >
            <div className="min-w-44 flex-1">
              <Field label="Name" hint={`Currently "${activeWorkspace.name}"`}>
                <input
                  id="workspace-rename"
                  value={renameTo}
                  onChange={(event) => setRenameTo(event.target.value)}
                  className={inputClass}
                  disabled={!manage}
                  placeholder={activeWorkspace.name}
                />
              </Field>
            </div>
            <div className="min-w-36">
              <Field
                label="Timezone"
                hint={`Currently ${activeWorkspace.timezone}`}
              >
                <input
                  id="workspace-timezone"
                  value={timezoneTo}
                  onChange={(event) => setTimezoneTo(event.target.value)}
                  className={inputClass}
                  disabled={!manage}
                  placeholder="Asia/Karachi"
                />
              </Field>
            </div>
            <Button
              onClick={() =>
                void run("rename", async () => {
                  await updateWorkspace(activeWorkspace.id, {
                    name: renameTo.trim() || undefined,
                    timezone: timezoneTo.trim() || undefined,
                  });
                  setRenameTo("");
                  setTimezoneTo("");
                  refresh();
                  await loadDetail(activeWorkspace.id, role);
                })
              }
              disabled={
                busy !== null ||
                !manage ||
                (!renameTo.trim() && !timezoneTo.trim())
              }
            >
              {busy === "rename" ? "Saving…" : "Save"}
            </Button>
          </form>
        </Card>
      )}

      {activeWorkspace && (
        <Card
          title={`Members — ${activeWorkspace.name}`}
          subtitle={
            manage
              ? "You can invite people and change roles here."
              : `You are ${role} in this workspace, so management actions are hidden.`
          }
          action={<RoleBadge role={activeWorkspace.role} />}
        >
          <ul className="divide-y divide-border">
            {members.map((member) => (
              <li
                key={member.user_id}
                className="flex flex-wrap items-center gap-2 py-2"
              >
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm">
                    {member.full_name ?? member.email ?? member.user_id}
                  </span>
                  {member.full_name && member.email && (
                    <span className="block truncate text-xs text-muted-foreground">
                      {member.email}
                    </span>
                  )}
                </span>

                {manage ? (
                  <select
                    id={`role-${member.user_id}`}
                    value={member.role}
                    onChange={(event) =>
                      void run(`role-${member.user_id}`, async () => {
                        await setMemberRole(
                          activeWorkspace.id,
                          member.user_id,
                          event.target.value as MemberRole,
                        );
                        await loadDetail(activeWorkspace.id, role);
                        refresh();
                      })
                    }
                    className={selectClass}
                  >
                    {ASSIGNABLE.map((option) => (
                      <option key={option} value={option}>
                        {option}
                      </option>
                    ))}
                  </select>
                ) : (
                  <RoleBadge role={member.role} />
                )}

                {manage && (
                  <Button
                    onClick={() =>
                      void run(`remove-${member.user_id}`, async () => {
                        await removeMember(activeWorkspace.id, member.user_id);
                        await loadDetail(activeWorkspace.id, role);
                        refresh();
                      })
                    }
                    disabled={busy !== null}
                    tone="danger"
                  >
                    Remove
                  </Button>
                )}
              </li>
            ))}
          </ul>

          {manage && (
            <>
              <form
                className="mt-4 flex flex-wrap items-end gap-2 border-t border-border pt-4"
                onSubmit={(event) => {
                  event.preventDefault();
                  void sendInvite(inviteEmail, inviteRole);
                }}
              >
                <div className="min-w-48 flex-1">
                  <Field label="Invite by email">
                    <input
                      id="invite-email"
                      type="email"
                      required
                      value={inviteEmail}
                      onChange={(event) => setInviteEmail(event.target.value)}
                      className={inputClass}
                      placeholder="teammate@example.com"
                    />
                  </Field>
                </div>
                <Field label="Role">
                  <select
                    id="invite-role"
                    value={inviteRole}
                    onChange={(event) =>
                      setInviteRole(event.target.value as MemberRole)
                    }
                    className={selectClass}
                  >
                    {ASSIGNABLE.map((option) => (
                      <option key={option} value={option}>
                        {option}
                      </option>
                    ))}
                  </select>
                </Field>
                <Button
                  onClick={() => void sendInvite(inviteEmail, inviteRole)}
                  disabled={busy !== null || !inviteEmail.includes("@")}
                >
                  {busy === "invite" ? "Inviting…" : "Invite"}
                </Button>
              </form>

              {sent && (
                <div className="mt-3" role="status" aria-live="polite">
                  <Note>
                    <span className="font-medium">
                      {sent.resent
                        ? `A new invitation was sent to ${sent.email}. The earlier link no longer works.`
                        : `Invitation sent to ${sent.email}.`}
                    </span>{" "}
                    It can take a minute or two, and may land in spam.
                    {sent.link && (
                      <>
                        {" "}
                        If it does not arrive, send them this link yourself — it only
                        works for {sent.email}:
                        <span className="mt-1.5 flex flex-wrap items-center gap-2">
                          <code className="min-w-0 flex-1 break-all font-mono text-xs">
                            {sent.link}
                          </code>
                          <Button
                            onClick={() => {
                              void navigator.clipboard
                                .writeText(sent.link ?? "")
                                .then(() => setCopied(true))
                                .catch(() => setCopied(false));
                            }}
                          >
                            {copied ? "Copied" : "Copy link"}
                          </Button>
                        </span>
                      </>
                    )}
                    {sent.token && (
                      <span className="mt-1.5 block">
                        Token (development only):{" "}
                        <code className="break-all font-mono text-xs">{sent.token}</code>
                      </span>
                    )}
                  </Note>
                </div>
              )}

              {invitations.length > 0 && (
                <div className="mt-4">
                  <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                    Pending invitations
                  </h3>
                  <ul className="mt-1.5 divide-y divide-border">
                    {invitations.map((invitation) => (
                      <li
                        key={invitation.id}
                        className="flex flex-wrap items-center gap-2 py-1.5 text-sm"
                      >
                        <span className="min-w-0 flex-1 truncate">
                          {invitation.email}
                        </span>
                        <RoleBadge role={invitation.role} />
                        <span className="font-mono text-xs text-muted-foreground/70">
                          expires{" "}
                          {new Date(invitation.expires_at).toLocaleDateString()}
                        </span>
                        <Button
                          onClick={() => void sendInvite(invitation.email, invitation.role)}
                          disabled={busy !== null}
                        >
                          Send again
                        </Button>
                        <Button
                          tone="danger"
                          disabled={busy !== null}
                          onClick={() =>
                            void run("invite", async () => {
                              await withdrawInvitation(activeWorkspace.id, invitation.id);
                              setSent(null);
                              await loadDetail(activeWorkspace.id, role);
                            })
                          }
                        >
                          Withdraw
                        </Button>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </>
          )}
        </Card>
      )}

      {activeWorkspace && manage && audit && (
        <Card
          title="Activity log"
          subtitle="Who changed what in this workspace, and when"
        >
          {audit.length === 0 ? (
            <p className="text-xs text-muted-foreground">
              Nothing recorded yet.
            </p>
          ) : (
            <ul className="divide-y divide-border">
              {audit.map((entry, index) => (
                <li
                  key={index}
                  className="flex flex-wrap items-baseline gap-2 py-1.5"
                >
                  <span className="font-mono text-xs text-muted-foreground">
                    {new Date(entry.at).toLocaleString()}
                  </span>
                  <span className="text-xs font-medium">
                    {developer ? entry.action : inWords(entry.action)}
                  </span>
                  {entry.target && (
                    <span className="min-w-0 truncate text-xs text-muted-foreground">
                      {entry.target}
                    </span>
                  )}
                  {developer && Object.keys(entry.meta).length > 0 && (
                    <span className="font-mono text-xs text-muted-foreground/70">
                      {JSON.stringify(entry.meta)}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </Card>
      )}
    </>
  );
}

/** Delete, with the amount of friction the thing being deleted deserves.
 *
 *  A sandbox goes on one click: it was built from a stranger's public pages
 *  minutes ago and holds nothing anybody typed. A real brand asks for its
 *  slug, because this ends contacts, drafts, sends and tracking history at
 *  once and the database cascades make it irreversible on commit.
 *
 *  Making both paths ask the same question would be the mistake. A prompt
 *  that fires on things nobody minds losing is a prompt people learn to click
 *  through — and then the one that mattered goes the same way.
 */
function DeleteWorkspace({
  workspace,
  onDone,
}: {
  workspace: Me["workspaces"][number];
  onDone: () => void;
}) {
  const [asking, setAsking] = useState(false);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const disposable = Boolean(workspace.sandbox);

  async function remove() {
    setBusy(true);
    setError(null);
    try {
      await deleteWorkspace(workspace.id, disposable ? undefined : typed);
      onDone();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
      setBusy(false);
    }
  }

  if (!asking) {
    return (
      <button
        type="button"
        onClick={() => setAsking(true)}
        className="mt-1 ml-3 cursor-pointer text-xs text-muted-foreground underline underline-offset-2 transition-colors hover:text-destructive"
      >
        {disposable ? "Delete test-drive" : "Delete workspace"}
      </button>
    );
  }

  return (
    <div className="mt-1.5 ml-3 flex flex-col gap-1.5 border-l-2 border-destructive/30 pl-3">
      <p className="text-xs text-subtle-foreground text-pretty">
        {disposable
          ? `Delete ${workspace.name}? It was built from public pages, so there is nothing of yours in it.`
          : `This deletes ${workspace.name} and every contact, draft, send and tracking record in it. Type ${workspace.slug} to confirm.`}
      </p>
      {error && (
        <p className="text-xs text-destructive-soft-foreground">{error}</p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {!disposable && (
          <input
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
            placeholder={workspace.slug}
            aria-label={`Type ${workspace.slug} to confirm`}
            className="h-8 rounded-md border border-input bg-card px-2 font-mono text-xs outline-none focus:border-ring"
          />
        )}
        <button
          type="button"
          onClick={() => void remove()}
          disabled={busy || (!disposable && typed !== workspace.slug)}
          className="h-8 cursor-pointer rounded-md bg-destructive-soft px-3 text-xs font-semibold text-destructive-soft-foreground transition disabled:cursor-not-allowed disabled:opacity-50"
        >
          {busy ? "Deleting…" : "Delete"}
        </button>
        <button
          type="button"
          onClick={() => setAsking(false)}
          className="h-8 cursor-pointer px-2 text-xs text-muted-foreground hover:text-foreground"
        >
          Cancel
        </button>
      </div>
    </div>
  );
}

/** "member.role_changed" as a person would say it: "Member role changed". */
function inWords(action: string): string {
  const words = action.replace(/[._]+/g, " ").trim();
  return words ? words[0].toUpperCase() + words.slice(1) : action;
}
