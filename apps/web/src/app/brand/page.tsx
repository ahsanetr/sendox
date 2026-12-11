"use client";

import { Globe, Loader2, PencilLine, Plus, RefreshCw, ShoppingCart } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { useCallback, useEffect, useState, type ReactNode } from "react";

import {
  getBrandKit,
  getBrandPages,
  getBrandPictures,
  getBrandProfile,
  getImportedData,
  getShopifyStatus,
  refreshBrandKit,
  type BrandPages,
  type BrandPictures,
  type BrandProfile,
  type ImportedData,
  type ShopifyStatus,
} from "@/lib/api";
import { useSession } from "@/lib/session";
import { ShopifyPanel } from "@/components/shopify-panel";
import { BrandAnalysis } from "@/components/brand/brand-analysis";
import { BrandPictureGrid, BrandProducts } from "@/components/brand/brand-collections";
import {
  BRAND_QUESTIONS,
  OnboardingWizard,
  isAnswered,
} from "@/components/brand/onboarding-wizard";
import { PageInspector } from "@/components/brand/page-inspector";
import { SiteFindings } from "@/components/brand/site-findings";
import { PageHeader } from "@/components/app/page-header";
import { Button, Pill, PillTabs } from "@/components/app/primitives";

/** Everything Sendox knows about the brand, and where it learned it.
 *
 *  Three sources across the top — the website, the store, the owner — and then
 *  what each one produced. The owner's answers open the screen because that is
 *  the precedence the generator uses: when the storefront and the owner
 *  disagree about who the audience is, the owner wins.
 */

type TabId = "answers" | "products" | "pictures" | "pages" | "facts";

/** What the summary cards and the tab counts are read from. Each part is null
 *  until it has loaded, or for good if it could not be: a figure without a
 *  source is left off the screen rather than guessed. */
type Overview = {
  profile: BrandProfile | null;
  pages: BrandPages | null;
  shopify: ShopifyStatus | null;
  imported: ImportedData | null;
  pictures: BrandPictures | null;
  siteUrl: string | null;
  /** When this was read, for saying how long ago the site was. */
  at: number;
};

const DAY = 86_400_000;

function host(url: string | null | undefined): string | null {
  if (!url) return null;
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return null;
  }
}

/** Calendar days between two moments, in the reader's own time zone. */
function daysBetween(then: Date, now: Date): number {
  const start = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  return Math.round((start(now) - start(then)) / DAY);
}

function readChip(readAt: string | undefined, at: number): string {
  if (!readAt) return "not read yet";
  const days = daysBetween(new Date(readAt), new Date(at));
  if (days <= 0) return "read today";
  if (days === 1) return "read yesterday";
  return `read ${days} days ago`;
}

function readWhen(readAt: string, at: number): string {
  const then = new Date(readAt);
  const time = then.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  const days = daysBetween(then, new Date(at));
  if (days <= 0) return `Today, ${time}`;
  if (days === 1) return `Yesterday, ${time}`;
  return `${then.toLocaleDateString(undefined, { day: "numeric", month: "short" })}, ${time}`;
}

const plural = (count: number, one: string, many: string) =>
  `${count.toLocaleString()} ${count === 1 ? one : many}`;

export default function BrandPage() {
  const { activeWorkspace } = useSession();
  const workspaceId = activeWorkspace?.id ?? null;

  const [overview, setOverview] = useState<Overview | null>(null);
  const [tab, setTab] = useState<TabId>("answers");
  const [storeOpen, setStoreOpen] = useState(false);
  const [reading, setReading] = useState(false);
  const [readError, setReadError] = useState<string | null>(null);
  // Bumped after the site is read again, so every panel below starts over
  // from what is now true.
  const [round, setRound] = useState(0);

  const load = useCallback(async () => {
    if (!workspaceId) return;
    const [profile, pages, shopify, imported, pictures, kit] = await Promise.all([
      getBrandProfile(workspaceId).catch(() => null),
      getBrandPages(workspaceId).catch(() => null),
      getShopifyStatus(workspaceId).catch(() => null),
      getImportedData(workspaceId).catch(() => null),
      getBrandPictures(workspaceId).catch(() => null),
      getBrandKit(workspaceId).catch(() => null),
    ]);
    setOverview({
      profile,
      pages,
      shopify,
      imported,
      pictures,
      siteUrl: kit?.kit.site_url ?? null,
      at: Date.now(),
    });
  }, [workspaceId]);

  useEffect(() => {
    const first = setTimeout(() => void load(), 0);
    return () => clearTimeout(first);
  }, [load]);

  // Shopify sends the merchant back here with the outcome in the address. The
  // panel that reports it is closed by default, so open it for them.
  useEffect(() => {
    const timer = setTimeout(() => {
      const params = new URLSearchParams(window.location.search);
      if (params.has("shopify_connected") || params.has("shopify_error")) setStoreOpen(true);
    }, 0);
    return () => clearTimeout(timer);
  }, []);

  const onProfileChange = useCallback((profile: BrandProfile) => {
    setOverview((was) => (was ? { ...was, profile } : was));
  }, []);

  const reload = useCallback(() => void load(), [load]);

  async function reread() {
    if (!workspaceId) return;
    setReading(true);
    setReadError(null);
    try {
      await refreshBrandKit(workspaceId);
      await load();
      setRound((was) => was + 1);
    } catch (reason: unknown) {
      setReadError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setReading(false);
    }
  }

  const profile = overview?.profile ?? null;
  const pages = overview?.pages ?? null;
  const shopify = overview?.shopify ?? null;
  const imported = overview?.imported ?? null;
  const pictures = overview?.pictures ?? null;
  const at = overview?.at ?? 0;
  const facts = profile?.site_facts ?? null;

  // ------------------------------------------------------------ the website
  const address = host(overview?.siteUrl) ?? host(pages?.pages[0]?.url);
  const websiteRows: Row[] = [];
  if (address) websiteRows.push({ label: "Address", value: address });
  if (pages) {
    const { included, pages: read } = pages.counts;
    websiteRows.push({
      label: "Pages read",
      value: included === read ? read.toLocaleString() : `${included} of ${read} in use`,
    });
  }
  if (facts?.read_at) {
    websiteRows.push({ label: "Last read", value: readWhen(facts.read_at, at) });
  }

  // -------------------------------------------------------------- the store
  const connected = (shopify?.stores ?? []).some((store) => store.connected);
  const storeRows: Row[] = [];
  if (imported) {
    const count = imported.counts.products;
    storeRows.push({
      label: "Products",
      value:
        count === 0
          ? "none yet"
          : connected
            ? count.toLocaleString()
            : `${count.toLocaleString()} from the website`,
    });
  }
  if (shopify) {
    storeRows.push({
      label: "Customers & orders",
      value:
        connected && imported
          ? plural(imported.counts.contacts, "customer", "customers")
          : connected
            ? "connected"
            : "need the store",
    });
  }

  // ------------------------------------------------------------ the answers
  const total = BRAND_QUESTIONS.length;
  const answeredQuestions = profile
    ? BRAND_QUESTIONS.filter((item) => isAnswered(profile, item.key))
    : [];
  const answered = answeredQuestions.length;
  const answerRows: Row[] = [];
  if (profile) {
    answerRows.push({
      label: "Answered",
      value:
        answered === 0
          ? "nothing yet"
          : answered === 1
            ? answeredQuestions[0].question
            : `${answered} questions`,
    });
    answerRows.push({
      label: "Still to go",
      value: answered === total ? "all done" : plural(total - answered, "question", "questions"),
    });
  }

  // ------------------------------------------------------------------- tabs
  const factCount = facts?.read_at
    ? (facts.coverage?.found?.length ?? 0) +
      (facts.announcements?.length ?? 0) +
      (facts.promotions?.length ?? 0) +
      (facts.navigation?.length ?? 0) +
      Object.keys(facts.socials ?? {}).length
    : undefined;

  const tabs: { id: TabId; label: string; count?: number | string }[] = [
    { id: "answers", label: "Your answers", count: profile ? `${answered}/${total}` : undefined },
    { id: "products", label: "Products", count: imported?.counts.products },
    { id: "pictures", label: "Pictures", count: pictures?.counts.usable },
    { id: "pages", label: "Pages read", count: pages?.counts.pages },
    { id: "facts", label: "Facts", count: factCount },
  ];

  return (
    <>
      <PageHeader
        title="Brand"
        description="What Sendox knows about how you sell, and where it learned it."
        action={
          <Button variant="quiet" onClick={() => void reread()} disabled={reading || !workspaceId}>
            {reading ? (
              <Loader2 className="mr-2 size-4 animate-spin" aria-hidden />
            ) : (
              <RefreshCw className="mr-2 size-4" aria-hidden />
            )}
            Re-read my website
          </Button>
        }
      />

      <div className="flex flex-col gap-5 px-4 pt-5 pb-10 sm:px-8">
        {readError && (
          <p
            role="alert"
            className="rounded-xl bg-destructive-soft px-4 py-3 text-sm text-destructive-soft-foreground"
          >
            Your website could not be read again. {readError}
          </p>
        )}

        <div className="grid gap-4 lg:grid-cols-3">
          <SummaryCard
            icon={Globe}
            title="Website"
            chip={overview ? readChip(facts?.read_at, at) : null}
            rows={websiteRows}
          />
          <SummaryCard
            icon={ShoppingCart}
            title="Shopify"
            chip={shopify ? (connected ? "connected" : "not connected") : null}
            rows={storeRows}
            action={
              connected ? (
                <Button variant="quiet" onClick={() => setStoreOpen((was) => !was)}>
                  Manage store
                </Button>
              ) : (
                <Button onClick={() => setStoreOpen((was) => !was)}>
                  <Plus className="mr-2 size-4" aria-hidden strokeWidth={2.5} />
                  Connect store
                </Button>
              )
            }
          />
          <SummaryCard
            icon={PencilLine}
            title="Your answers"
            chip={profile ? `${answered} of ${total}` : null}
            rows={answerRows}
          />
        </div>

        {storeOpen && (
          <ShopifyPanel key={`store-${round}`} onClose={() => setStoreOpen(false)} onChange={reload} />
        )}

        <PillTabs tabs={tabs} value={tab} onChange={setTab} label="What Sendox knows" />

        {/* Kept mounted while another tab is open, so an answer half-typed is
            still there on the way back. */}
        <div hidden={tab !== "answers"}>
          <OnboardingWizard key={`answers-${round}`} onProfileChange={onProfileChange} />
        </div>

        {tab === "products" && (
          <BrandProducts
            data={imported}
            fromStore={connected}
            currency={profile?.addressing?.currency ?? null}
          />
        )}

        {tab === "pictures" && <BrandPictureGrid data={pictures} />}

        {tab === "pages" && <PageInspector key={`pages-${round}`} onChange={reload} />}

        {tab === "facts" && (
          <div key={`facts-${round}`} className="flex flex-col gap-6">
            <TabSection
              title="What Sendox found on your site"
              description="Facts read from your header, footer and help pages, and the pages it looked for and could not find. Emails may repeat what is here."
            >
              <SiteFindings />
            </TabSection>
            <TabSection
              title="What Sendox worked out"
              description="Read from your catalogue and storefront copy, not from your answers. Where the two disagree, that is shown rather than smoothed over."
            >
              <BrandAnalysis />
            </TabSection>
          </div>
        )}
      </div>
    </>
  );
}

type Row = { label: string; value: string };

/** One source of what Sendox knows: what it is, its state, and its figures. */
function SummaryCard({
  icon: Icon,
  title,
  chip,
  rows,
  action,
}: {
  icon: LucideIcon;
  title: string;
  /** Null while the state is not yet known. */
  chip: string | null;
  rows: Row[];
  action?: ReactNode;
}) {
  return (
    <section className="panel flex min-w-0 flex-col p-5">
      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1.5">
        <Icon className="size-5 shrink-0 text-primary" aria-hidden />
        <h2 className="text-base font-semibold">{title}</h2>
        {chip && (
          <span className="ml-auto flex">
            <Pill tone="neutral">{chip}</Pill>
          </span>
        )}
      </div>
      <dl className="mt-3.5 flex flex-col gap-2.5">
        {rows.map((row) => (
          <div
            key={row.label}
            className="flex items-baseline justify-between gap-4 text-[0.8125rem]"
          >
            <dt className="shrink-0 text-muted-foreground">{row.label}</dt>
            <dd className="min-w-0 truncate text-right font-semibold" title={row.value}>
              {row.value}
            </dd>
          </div>
        ))}
      </dl>
      {action && <div className="mt-4 flex">{action}</div>}
    </section>
  );
}

function TabSection({
  title,
  description,
  children,
}: {
  title: string;
  description: string;
  children: ReactNode;
}) {
  return (
    <section>
      <h2 className="text-[0.9375rem] font-semibold">{title}</h2>
      <p className="mt-1 mb-3.5 max-w-prose text-[0.8125rem] leading-relaxed text-muted-foreground">
        {description}
      </p>
      {children}
    </section>
  );
}
