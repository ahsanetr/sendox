"use client";

import { CheckCircle2, CircleDashed, Compass, ExternalLink } from "lucide-react";
import { useEffect, useState } from "react";

import { getBrandProfile, type SiteFacts } from "@/lib/api";
import { useSession } from "@/lib/session";
import { EmptyState } from "@/components/app/primitives";

/** What the crawl read outside the pages' own text, and what it did not find.
 *
 *  The second half is the reason this exists. An email that never mentions
 *  returns looks the same whether the brand has no returns policy or Sendox
 *  simply never found the page — and only one of those is the merchant's to
 *  fix. So a page that was looked for and not found is listed, not omitted.
 *
 *  Read-only. Everything here is what the site says today, so the place to
 *  change it is the site; the next crawl picks it up.
 */

const PAGE_LABEL: Record<string, string> = {
  about: "About page",
  shipping: "Shipping information",
  returns: "Returns policy",
  faq: "FAQ",
  contact: "Contact page",
};

/** Why the missing page matters, in terms of what an email can then say. */
const WHY: Record<string, string> = {
  about: "Without it, emails know your products but not your story.",
  shipping: "Without it, emails cannot mention delivery times or costs.",
  returns: "Without it, emails cannot reassure people about sending things back.",
  faq: "Without it, emails miss the questions your customers actually ask.",
  contact: "Without it, your email footer has no way to reach you.",
};

const SOCIAL_LABEL: Record<string, string> = {
  instagram: "Instagram",
  facebook: "Facebook",
  tiktok: "TikTok",
  youtube: "YouTube",
  pinterest: "Pinterest",
  x: "X",
  linkedin: "LinkedIn",
  snapchat: "Snapchat",
};

export function SiteFindings() {
  const { activeWorkspace } = useSession();
  const workspaceId = activeWorkspace?.id ?? null;

  const [facts, setFacts] = useState<SiteFacts | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!workspaceId) return;
    let live = true;
    void getBrandProfile(workspaceId)
      .then((profile) => {
        if (live) {
          setFacts(profile.site_facts ?? {});
          setError(null);
        }
      })
      .catch((reason: unknown) => {
        if (live) setError(reason instanceof Error ? reason.message : String(reason));
      });
    return () => {
      live = false;
    };
  }, [workspaceId]);

  if (error) {
    return (
      <p className="rounded-xl bg-destructive-soft px-4 py-3 text-sm text-destructive-soft-foreground" role="alert">
        Could not load what was found on your site. {error}
      </p>
    );
  }
  if (!facts) return null;

  if (!facts.read_at) {
    return (
      <EmptyState
        icon={Compass}
        headline="Nothing read yet"
        body="Once Sendox has read your site, the facts Sendox picked up from it — and the pages it could not find — are listed here."
      />
    );
  }

  const found = facts.coverage?.found ?? [];
  const missing = facts.coverage?.missing ?? [];
  const pages = facts.pages ?? {};
  const socials = Object.entries(facts.socials ?? {});
  const announcements = facts.announcements ?? [];
  const promotions = facts.promotions ?? [];
  const navigation = facts.navigation ?? [];
  const total = Object.values(facts.read ?? {}).reduce((sum, count) => sum + count, 0);

  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <div className="panel px-5 py-5">
        <h3 className="text-[0.9375rem] font-semibold">Pages a shop is expected to have</h3>
        <p className="mt-1 text-[0.8125rem] leading-relaxed text-muted-foreground">
          {total} {total === 1 ? "page" : "pages"} read on{" "}
          {new Date(facts.read_at).toLocaleDateString(undefined, {
            day: "numeric",
            month: "long",
            year: "numeric",
          })}
          .
        </p>
        <ul className="mt-4 flex flex-col gap-3">
          {found.map((role) => {
            const page = pages[role];
            return (
              <li key={role} className="flex items-start gap-2.5 text-sm">
                <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-primary" aria-hidden />
                <span className="min-w-0">
                  <span className="font-medium">{PAGE_LABEL[role] ?? role}</span>
                  <span className="sr-only"> — found</span>
                  {page && (
                    <a
                      href={page.url}
                      target="_blank"
                      rel="noreferrer noopener"
                      className="mt-0.5 flex items-center gap-1 truncate text-xs text-muted-foreground hover:text-foreground hover:underline"
                    >
                      <span className="truncate">{page.label || page.url}</span>
                      <ExternalLink className="size-3 shrink-0" aria-hidden />
                    </a>
                  )}
                </span>
              </li>
            );
          })}
          {missing.map((role) => (
            <li key={role} className="flex items-start gap-2.5 text-sm">
              <CircleDashed className="mt-0.5 size-4 shrink-0 text-attention" aria-hidden />
              <span>
                <span className="font-medium">{PAGE_LABEL[role] ?? role}</span>{" "}
                <span className="text-attention-soft-foreground">— not found</span>
                <span className="mt-0.5 block text-xs leading-relaxed text-muted-foreground">
                  {WHY[role]}
                </span>
              </span>
            </li>
          ))}
        </ul>
        {missing.length > 0 && (
          <p className="mt-4 rounded-xl bg-surface-sunken px-3.5 py-3 text-xs leading-relaxed text-subtle-foreground">
            If your shop has one of these, link to it from your menu or footer and have Sendox read
            the storefront again. Sendox follows the links on your home page.
          </p>
        )}
      </div>

      <div className="panel flex flex-col gap-5 px-5 py-5">
        <Finding
          title="Announcements on your site"
          source={facts.sources?.announcements}
          empty="No announcement bar was found above your header."
          has={announcements.length > 0}
        >
          <ul className="flex flex-col gap-1.5">
            {announcements.map((line) => (
              <li key={line} className="rounded-xl bg-surface-sunken px-3.5 py-2.5 text-sm font-medium">
                {line}
              </li>
            ))}
          </ul>
          <p className="mt-2 text-xs leading-relaxed text-muted-foreground">
            Standing offers. Emails may repeat these, because your site states them to
            every visitor all the time.
          </p>
        </Finding>

        {/* Shown only when there is one. Its absence is not a finding. */}
        {promotions.length > 0 && (
          <Finding
            title="Promotions running when Sendox last looked"
            source={facts.sources?.promotions}
            empty=""
            has
          >
            <ul className="flex flex-col gap-1.5">
              {promotions.map((line) => (
                <li
                  key={line}
                  className="rounded-xl bg-attention-soft px-3.5 py-2.5 text-sm text-attention-soft-foreground"
                >
                  {line}
                </li>
              ))}
            </ul>
            <p className="mt-2 text-xs leading-relaxed text-muted-foreground">
              These are treated as temporary. An email only mentions one if you ask for an
              email about it, and only for a few days after your site was last read —
              have Sendox read your site again to keep a running promotion usable.
            </p>
          </Finding>
        )}

        <Finding
          title="What you call your categories"
          source={facts.sources?.navigation}
          empty="Your menu could not be read."
          has={navigation.length > 0}
        >
          <ul className="flex flex-wrap gap-1.5">
            {navigation.map((label) => (
              <li
                key={label}
                className="rounded-full bg-surface-sunken px-2.5 py-1 text-xs font-medium"
              >
                {label}
              </li>
            ))}
          </ul>
        </Finding>

        <Finding
          title="Social accounts"
          source={facts.sources?.socials}
          empty="No social accounts are linked from your home page."
          has={socials.length > 0}
        >
          <ul className="flex flex-wrap gap-x-4 gap-y-1.5">
            {socials.map(([network, url]) => (
              <li key={network}>
                <a
                  href={url}
                  target="_blank"
                  rel="noreferrer noopener"
                  className="prose-link inline-flex items-center gap-1 text-sm"
                >
                  {SOCIAL_LABEL[network] ?? network}
                  <ExternalLink className="size-3" aria-hidden />
                </a>
              </li>
            ))}
          </ul>
        </Finding>
      </div>
    </div>
  );
}

/** One kind of fact: what was found and where, or a plain "not found". */
function Finding({
  title,
  source,
  empty,
  has,
  children,
}: {
  title: string;
  source?: string;
  empty: string;
  has: boolean;
  children: React.ReactNode;
}) {
  return (
    <div>
      <h3 className="text-[0.9375rem] font-semibold">{title}</h3>
      {has ? (
        <>
          {source && (
            <p className="mt-0.5 mb-2.5 text-xs text-muted-foreground">Read from {source}.</p>
          )}
          {children}
        </>
      ) : (
        <p className="mt-1 text-sm text-muted-foreground">{empty}</p>
      )}
    </div>
  );
}
