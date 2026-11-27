"use client";

import { MessageStudio } from "@/components/messages/message-studio";
import { PageHeader } from "@/components/app/page-header";
import { Section } from "@/components/app/primitives";

/** Where the writing happens (M10), and where the prompt behind it is read (M8).
 *
 *  Separate from Campaigns on purpose. A campaign is an audience, a schedule
 *  and a send; none of those exist yet. A draft is a thing the agent wrote,
 *  which does, and conflating the two would mean a screen half of whose
 *  controls are inert.
 */
export default function MessagesPage() {
  return (
    <>
      <PageHeader
        title="Messages"
        description="Drafts written by the Copywriting Agent, and the exact prompt behind each one."
      />
      <Section tone="authored">
        <MessageStudio />
      </Section>
    </>
  );
}
