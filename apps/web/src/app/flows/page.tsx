"use client";

import { Workflow } from "lucide-react";

import { PageHeader } from "@/components/app/page-header";
import { QuickPrompt } from "@/components/app/prompt-bar";
import { EmptyState, Section } from "@/components/app/primitives";

export default function FlowsPage() {
  return (
    <>
      <PageHeader
        title="Flows"
        description="Sequences that run themselves when a customer does something."
      />
      <div className="px-4 pt-6 sm:px-8">
        <QuickPrompt
          description="Describe one email of the sequence in one line. Sendox writes it, designs it and checks it; you approve before anything is sent."
          placeholder="A welcome email for people who have just subscribed"
        />
      </div>
      <Section>
        <EmptyState
          icon={Workflow}
          headline="Flows arrive in a later release"
          body="Abandoned cart, welcome and post-purchase sequences are scheduled for the next release."
        />
      </Section>
    </>
  );
}
