"use client";

import { DomainWizard } from "@/components/sending/domain-wizard";
import { PageHeader } from "@/components/app/page-header";
import { Section } from "@/components/app/primitives";

/** Domain authentication, and what Amazon will currently allow (M16).
 *
 *  Its own screen rather than a tab under Settings. Settings is where you
 *  change something you already have; this is a task with a beginning and an
 *  end, performed once, that blocks every send until it is finished.
 */
export default function SendingPage() {
  return (
    <>
      <PageHeader
        title="Sending"
        description="Prove to Gmail that mail from your domain is really yours. Nothing can be sent until this is done."
      />
      <Section tone="teal">
        <DomainWizard />
      </Section>
    </>
  );
}
