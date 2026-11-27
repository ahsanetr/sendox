"use client";

import { Users } from "lucide-react";
import Link from "next/link";

import { getImportedData } from "@/lib/api";
import { useSession } from "@/lib/session";
import { usePolledResource } from "@/lib/use-polled-resource";
import { PageHeader } from "@/components/app/page-header";
import { Button, EmptyState, Figures, Pill, Section, Table } from "@/components/app/primitives";

export default function ContactsPage() {
  const { activeWorkspace } = useSession();
  const { data } = usePolledResource(
    () => (activeWorkspace ? getImportedData(activeWorkspace.id) : Promise.resolve(null)),
    undefined,
    [activeWorkspace?.id],
  );

  const contacts = data?.top_contacts ?? [];

  return (
    <>
      <PageHeader
        title="Contacts"
        description="Everyone who has bought from you or signed up, with what they have done."
      />

      <Section title="Overview">
        {contacts.length === 0 ? (
          <EmptyState
            icon={Users}
            headline="No contacts yet"
            body="Contacts arrive when you import your Shopify store."
            action={
              <Link href="/brand">
                <Button>Import your store</Button>
              </Link>
            }
          />
        ) : (
          <>
            <Figures
              items={[
                { label: "Contacts", value: (data?.counts.contacts ?? 0).toLocaleString() },
                {
                  label: "Subscribed",
                  value: contacts.filter((c) => c.consent === "subscribed").length.toString(),
                  hint: "Only these can be emailed",
                },
                { label: "Events recorded", value: (data?.counts.events ?? 0).toLocaleString() },
              ]}
            />
            <div className="mt-5">
              <Table
                columns={[
                  { label: "Contact" },
                  { label: "Consent" },
                  { label: "Orders", align: "right" },
                  { label: "Spent", align: "right" },
                ]}
                footer={
                  <span>
                    Showing the ten highest-spending contacts. Search, filtering and the
                    per-contact timeline arrive with the rest of module 5.
                  </span>
                }
              >
                {contacts.map((contact) => (
                  <tr key={contact.email} className="row-hover">
                    <td className="px-4 py-2.5">
                      <span className="flex items-center gap-2.5">
                        <span
                          aria-hidden
                          className="grid size-8 shrink-0 place-items-center rounded-full bg-primary-soft text-xs font-semibold text-primary-soft-foreground"
                        >
                          {contactInitials(contact.name, contact.email)}
                        </span>
                        <span className="flex min-w-0 flex-col">
                          <span className="truncate font-semibold">
                            {contact.name ?? "—"}
                          </span>
                          <span className="truncate text-xs text-muted-foreground">
                            {contact.email}
                          </span>
                        </span>
                      </span>
                    </td>
                    <td className="px-4 py-2.5">
                      <Pill tone={contact.consent === "subscribed" ? "positive" : "neutral"}>
                        {contact.consent}
                      </Pill>
                    </td>
                    <td className="tabular px-4 py-2.5 text-right">{contact.orders}</td>
                    <td className="tabular px-4 py-2.5 text-right font-semibold">
                      {contact.spent.toFixed(2)}
                    </td>
                  </tr>
                ))}
              </Table>
            </div>
          </>
        )}
      </Section>
    </>
  );
}

/** Two letters from a name, or from the local part of the email when the store
 *  never recorded one — which Shopify imports often do not. */
function contactInitials(name: string | null | undefined, email: string): string {
  const source = name?.trim() || email.split("@")[0];
  const words = source.split(/[\s._-]+/).filter(Boolean);
  if (words.length === 0) return "?";
  if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
  return (words[0][0] + words[1][0]).toUpperCase();
}
