"use client";

import { Mail } from "lucide-react";

import { PageHeader } from "@/components/app/page-header";
import { QuickPrompt } from "@/components/app/prompt-bar";
import { EmptyState, Section } from "@/components/app/primitives";

export default function CampaignsPage() {
  return (
    <>
      <PageHeader
        title="Campaigns"
        description="One-off sends: a launch, a sale, a newsletter."
      />
      <div className="px-4 pt-6 sm:px-8">
        <QuickPrompt
          description="Describe the campaign in one line. Sendox writes it, designs it and checks it; you approve before anything is sent."
          placeholder="A launch email for the new collection, to everyone who subscribed"
        />
      </div>
      <Section>
        <EmptyState
          icon={Mail}
          headline="Campaigns arrive in a later release"
          body="The campaign engine is scheduled for the release after this one. Until then, connect your store so Sendox has something to write about."
        />
      </Section>
    </>
  );
}
