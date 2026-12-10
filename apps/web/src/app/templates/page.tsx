"use client";

import { BookOpen, TriangleAlert } from "lucide-react";

import { getTemplates, type CampaignTemplate } from "@/lib/api";
import { usePolledResource } from "@/lib/use-polled-resource";
import { PageHeader } from "@/components/app/page-header";
import { EmptyState, Pill, Section } from "@/components/app/primitives";

/** The shared library of campaign archetypes.
 *
 *  Identical in every workspace, because these are written by us rather than
 *  taken from any brand — which is also why each one names its failure mode.
 *  A gallery of attractive examples tells a merchant what good looks like; it
 *  does not tell them what goes wrong, and that is the part they cannot get
 *  from looking.
 *
 *  Nothing here is applied automatically, and nothing here is a template.
 *  The Design Agent reads this library as design inspiration — it is shown
 *  several of these entries and designs its own email from them, the way a
 *  designer works from references pinned to a wall. It never picks one and
 *  fills it in.
 */
export default function TemplatesPage() {
  const { data } = usePolledResource(() => getTemplates(), undefined, []);
  const templates = data?.templates ?? [];

  return (
    <>
      <PageHeader
        title="Campaign library"
        description="Kinds of email worth sending, when each one works, and what usually goes wrong with it."
      />

      <Section tone="teal">
        {templates.length === 0 ? (
          <EmptyState
            icon={BookOpen}
            headline="The library is empty"
            body="Email templates will appear here once they have been added."
          />
        ) : (
          <ul className="stagger grid gap-4 lg:grid-cols-2">
            {templates.map((template) => (
              <TemplateCard key={template.slug} template={template} />
            ))}
          </ul>
        )}
      </Section>
    </>
  );
}

function TemplateCard({ template }: { template: CampaignTemplate }) {
  return (
    <li className="panel rise flex flex-col gap-3 rounded-xl p-5">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-base font-bold tracking-[-0.015em]">
          {template.name}
        </h3>
        <Pill tone="teal">{template.layout_id}</Pill>
      </div>

      <p className="text-[0.9375rem] leading-snug text-pretty">
        {template.goal}
      </p>

      <div>
        <p className="text-xs font-medium text-muted-foreground">
          When it works
        </p>
        <p className="mt-1 text-[0.8125rem] leading-relaxed text-pretty text-subtle-foreground">
          {template.when_to_use}
        </p>
      </div>

      {/* The failure mode gets its own treatment because it is the reason
          this library is worth more than a folder of screenshots. */}
      <div className="flex gap-2.5 rounded-lg bg-attention-soft px-3 py-2.5">
        <TriangleAlert
          className="mt-0.5 size-4 shrink-0 text-attention-soft-foreground"
          aria-hidden
        />
        <p className="text-[0.8125rem] leading-relaxed text-pretty text-attention-soft-foreground">
          {template.pitfall}
        </p>
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <p className="text-xs font-medium text-muted-foreground">
            Subject lines like
          </p>
          <ul className="mt-1 flex flex-col gap-1">
            {template.subject_examples.map((line) => (
              <li
                key={line}
                className="border-l-2 border-border pl-2 text-[0.8125rem] italic text-subtle-foreground"
              >
                {line}
              </li>
            ))}
          </ul>
        </div>
        <div>
          <p className="text-xs font-medium text-muted-foreground">
            How it is built
          </p>
          <ol className="mt-1 flex flex-col gap-1">
            {template.structure.map((step, index) => (
              <li
                key={step}
                className="flex gap-2 text-[0.8125rem] text-subtle-foreground"
              >
                <span className="tabular shrink-0 font-semibold text-teal">
                  {index + 1}
                </span>
                <span className="text-pretty">{step}</span>
              </li>
            ))}
          </ol>
        </div>
      </div>
    </li>
  );
}
