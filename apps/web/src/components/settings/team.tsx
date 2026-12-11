"use client";

import { Mail } from "lucide-react";
import { useState, type ReactNode } from "react";

import {
  removeMember,
  setMemberRole,
  withdrawInvitation,
  type Me,
  type Member,
  type MemberRole,
} from "@/lib/api";
import { useDeveloperView, useSession } from "@/lib/session";
import { Button, Pill } from "@/components/app/primitives";

import type { SentInvite, Team } from "./data";
import {
  Avatar,
  ErrorLine,
  InfoLine,
  ROLE_NAMES,
  SelectInput,
  SettingsCard,
  TextInput,
  canManage,
  roleLabel,
} from "./parts";

type Workspace = Me["workspaces"][number];

const ASSIGNABLE: MemberRole[] = ["viewer", "editor", "admin", "owner"];
const ROLE_OPTIONS = ASSIGNABLE.map((role) => ({ value: role, label: ROLE_NAMES[role] }));

/** A log entry points at a person by their address, or at a record by its
 *  key. The key means nothing to a merchant, so only an address is shown to
 *  them; the rest is kept for the people who run Sendox. */
const AN_ADDRESS = /^[^@\s]+@[^@\s]+$/;

function nameOf(member: Member): string {
  return member.full_name ?? member.email ?? "Someone on the team";
}

/** A person: initials, name, address. What sits to the right is the caller's. */
function Person({ member, children }: { member: Member; children: ReactNode }) {
  return (
    <li className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border border-border px-3 py-2.5">
      <Avatar name={nameOf(member)} />
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[0.875rem] font-semibold">{nameOf(member)}</span>
        {member.full_name && member.email && (
          <span className="block truncate text-xs text-muted-foreground">{member.email}</span>
        )}
      </span>
      {children}
    </li>
  );
}

/** What the last invitation did, and the link in case the email never lands. */
function InviteResult({ sent }: { sent: SentInvite }) {
  const [copied, setCopied] = useState(false);
  return (
    <InfoLine>
      <span className="font-semibold">
        {sent.resent
          ? `A new invitation was sent to ${sent.email}. The earlier link no longer works.`
          : `Invitation sent to ${sent.email} as ${ROLE_NAMES[sent.role].toLowerCase()}.`}
      </span>{" "}
      It can take a minute or two, and may land in spam.
      {sent.link && (
        <>
          {" "}
          If it does not arrive, send them this link yourself — it only works for {sent.email}:
          <span className="mt-2 flex flex-wrap items-center gap-2">
            <code className="min-w-0 flex-1 font-mono text-xs break-all">{sent.link}</code>
            <button
              type="button"
              onClick={() => {
                void navigator.clipboard
                  .writeText(sent.link ?? "")
                  .then(() => setCopied(true))
                  .catch(() => setCopied(false));
              }}
              className="h-8 shrink-0 cursor-pointer rounded-full border border-input bg-card px-3.5 text-xs font-semibold text-foreground transition-colors hover:bg-surface-sunken"
            >
              {copied ? "Copied" : "Copy link"}
            </button>
          </span>
        </>
      )}
      {sent.token && (
        <span className="mt-1.5 block">
          Token (development only): <code className="font-mono text-xs break-all">{sent.token}</code>
        </span>
      )}
    </InfoLine>
  );
}

/** The team at a glance, beside the workspace's details: who is in, and a
 *  one-line way to ask somebody else in. Roles are changed on the Team tab. */
export function TeamCard({ team }: { team: Team }) {
  const { role } = useSession();
  const [email, setEmail] = useState("");
  const manage = canManage(role);

  async function send() {
    if (!email.includes("@")) return;
    // The same default the full form starts on: somebody asked in from here
    // can look, and is given more on the Team tab by whoever asked them.
    if (await team.invite(email, "viewer")) setEmail("");
  }

  return (
    <SettingsCard
      title="Team"
      caption="Everyone who can work in this workspace. Only the merchant can delete it."
    >
      {team.error && <ErrorLine>{team.error}</ErrorLine>}

      <ul className="flex flex-col gap-2.5">
        {team.members.map((member) => (
          <Person key={member.user_id} member={member}>
            <Pill tone="neutral" dot={false}>
              {roleLabel(member.role)}
            </Pill>
          </Person>
        ))}
      </ul>

      {manage && (
        <form
          className="flex flex-wrap items-center gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            void send();
          }}
        >
          <div className="flex min-w-[11rem] flex-1">
            <TextInput
              id="team-invite-email"
              type="email"
              icon={Mail}
              value={email}
              onChange={setEmail}
              placeholder="Email address"
              ariaLabel="Invite by email"
              autoComplete="off"
              required
            />
          </div>
          <Button type="submit" disabled={team.busy !== null || !email.includes("@")}>
            {team.busy === "invite" ? "Inviting…" : "Invite"}
          </Button>
        </form>
      )}

      {team.sent && <InviteResult sent={team.sent} />}
    </SettingsCard>
  );
}

/** The whole of the team: roles, removal, open invitations, and the log of
 *  who changed what. */
export function TeamTab({ workspace, team }: { workspace: Workspace; team: Team }) {
  const { role, refresh } = useSession();
  const developer = useDeveloperView();
  const [email, setEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<MemberRole>("viewer");
  const manage = canManage(role);
  const waiting = team.busy !== null;

  async function send() {
    if (!email.includes("@")) return;
    if (await team.invite(email, inviteRole)) setEmail("");
  }

  return (
    <div className="flex max-w-[52rem] flex-col gap-5">
      <SettingsCard
        title="Members"
        caption={
          manage
            ? `Who can work in ${workspace.name}, and what each of them may do.`
            : `Who can work in ${workspace.name}. Only the merchant and admins can change this.`
        }
      >
        {team.error && <ErrorLine>{team.error}</ErrorLine>}

        <ul className="flex flex-col gap-2.5">
          {team.members.map((member) => (
            <Person key={member.user_id} member={member}>
              {manage ? (
                <div className="flex flex-wrap items-center gap-2">
                  <div className="w-32">
                    <SelectInput
                      id={`role-${member.user_id}`}
                      ariaLabel={`Role of ${nameOf(member)}`}
                      value={member.role}
                      disabled={waiting}
                      options={ROLE_OPTIONS}
                      onChange={(next) =>
                        void team
                          .run(`role-${member.user_id}`, () =>
                            setMemberRole(workspace.id, member.user_id, next as MemberRole),
                          )
                          .then((ok) => ok && refresh())
                      }
                    />
                  </div>
                  <button
                    type="button"
                    disabled={waiting}
                    onClick={() =>
                      void team
                        .run(`remove-${member.user_id}`, () =>
                          removeMember(workspace.id, member.user_id),
                        )
                        .then((ok) => ok && refresh())
                    }
                    className="h-10 cursor-pointer rounded-full border border-destructive/40 px-4 text-[0.8125rem] font-semibold text-destructive transition-colors hover:bg-destructive-soft disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    Remove
                  </button>
                </div>
              ) : (
                <Pill tone="neutral" dot={false}>
                  {roleLabel(member.role)}
                </Pill>
              )}
            </Person>
          ))}
        </ul>
      </SettingsCard>

      {manage && (
        <SettingsCard
          title="Invite someone"
          caption="They get an email with a link. It only works for the address you send it to."
        >
          <form
            className="flex flex-wrap items-center gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              void send();
            }}
          >
            <div className="flex min-w-[12rem] flex-[2]">
              <TextInput
                id="invite-email"
                type="email"
                icon={Mail}
                value={email}
                onChange={setEmail}
                placeholder="Email address"
                ariaLabel="Invite by email"
                autoComplete="off"
                required
              />
            </div>
            <div className="w-32">
              <SelectInput
                id="invite-role"
                ariaLabel="Role"
                value={inviteRole}
                options={ROLE_OPTIONS}
                onChange={(next) => setInviteRole(next as MemberRole)}
              />
            </div>
            <Button type="submit" disabled={waiting || !email.includes("@")}>
              {team.busy === "invite" ? "Inviting…" : "Invite"}
            </Button>
          </form>

          {team.sent && <InviteResult sent={team.sent} />}

          {team.invitations.length > 0 && (
            <div className="flex flex-col gap-2">
              <h3 className="text-[0.8125rem] font-semibold">Waiting for an answer</h3>
              <ul className="flex flex-col gap-2">
                {team.invitations.map((invitation) => (
                  <li
                    key={invitation.id}
                    className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2 rounded-xl bg-surface-sunken px-3 py-2.5"
                  >
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-[0.875rem] font-medium">
                        {invitation.email}
                      </span>
                      <span className="block text-xs text-muted-foreground">
                        Expires {new Date(invitation.expires_at).toLocaleDateString()}
                      </span>
                    </span>
                    <Pill tone="neutral" dot={false}>
                      {ROLE_NAMES[invitation.role]}
                    </Pill>
                    <button
                      type="button"
                      disabled={waiting}
                      onClick={() => void team.invite(invitation.email, invitation.role)}
                      className="h-8 cursor-pointer rounded-full border border-input bg-card px-3.5 text-xs font-semibold transition-colors hover:bg-muted disabled:cursor-not-allowed disabled:opacity-40"
                    >
                      Send again
                    </button>
                    <button
                      type="button"
                      disabled={waiting}
                      onClick={() =>
                        void team.run("withdraw", async () => {
                          await withdrawInvitation(workspace.id, invitation.id);
                          team.clearSent();
                        })
                      }
                      className="h-8 cursor-pointer rounded-full border border-destructive/40 px-3.5 text-xs font-semibold text-destructive transition-colors hover:bg-destructive-soft disabled:cursor-not-allowed disabled:opacity-40"
                    >
                      Withdraw
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </SettingsCard>
      )}

      {manage && team.audit && (
        <SettingsCard title="Activity" caption="Who changed what in this workspace, and when.">
          {team.audit.length === 0 ? (
            <p className="text-[0.8125rem] text-muted-foreground">Nothing recorded yet.</p>
          ) : (
            <ul className="flex flex-col divide-y divide-border">
              {team.audit.map((entry, index) => (
                <li key={index} className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-0.5 py-2">
                  <span className="text-[0.8125rem] font-medium">
                    {developer ? entry.action : inWords(entry.action)}
                  </span>
                  {entry.target && (developer || AN_ADDRESS.test(entry.target)) && (
                    <span className="min-w-0 truncate text-[0.8125rem] text-muted-foreground">
                      {entry.target}
                    </span>
                  )}
                  <span className="ml-auto text-xs text-muted-foreground">
                    {new Date(entry.at).toLocaleString()}
                  </span>
                  {developer && Object.keys(entry.meta).length > 0 && (
                    <span className="w-full font-mono text-xs break-all text-muted-foreground/70">
                      {JSON.stringify(entry.meta)}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </SettingsCard>
      )}
    </div>
  );
}

/** "member.role_changed" as a person would say it: "Member role changed". */
function inWords(action: string): string {
  const words = action.replace(/[._]+/g, " ").trim();
  return words ? words[0].toUpperCase() + words.slice(1) : action;
}
