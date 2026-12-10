"use client";

import { AiStatus } from "@/components/dev/ai-status";
import { BrandKnowledge } from "@/components/dev/brand-knowledge";
import { BuildStatusPanel } from "@/components/dev/build-status";
import { CapabilityChecks } from "@/components/dev/capability-checks";
import { DatabaseStatus } from "@/components/dev/database-status";
import { RuntimeStatus } from "@/components/dev/runtime-status";
import { ServiceHealth } from "@/components/dev/service-health";
import { PageHeader } from "@/components/app/page-header";
import { useSession } from "@/lib/session";

/** The developer dashboard, kept out of the product.
 *
 *  It is reachable without signing in on purpose: it is how you check whether
 *  the platform is up, which matters most when it is not.
 */
export default function SystemPage() {
  const { me, loading } = useSession();
  // A signed-in shop owner who finds this address is shown nothing of how
  // the product runs. Signed out it still answers, for the reason above.
  if (!loading && me && !me.platform_admin) {
    return (
      <div className="mx-auto w-full max-w-3xl">
        <PageHeader title="Page not found" description="There is nothing at this address." />
      </div>
    );
  }
  return (
    <div className="mx-auto w-full max-w-3xl">
      <PageHeader
        title="System"
        description="What is wired up and working, read from the running backend. Internal — not part of the product."
      />
      <div className="space-y-4 px-4 sm:px-8 pt-6">
        <RuntimeStatus />
        <ServiceHealth />
        <DatabaseStatus />
        <CapabilityChecks />
        <BrandKnowledge />
        <AiStatus />
        <BuildStatusPanel />
      </div>
    </div>
  );
}
