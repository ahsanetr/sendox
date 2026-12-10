// Typed client for the Sendox API. One place that knows the base URL and the
// response shapes, so components stay free of fetch plumbing.

import { reportHandled } from "@/lib/report";
import { classify, describe, withRetry } from "@/lib/retry";
import { JOB_TIMEOUT_MS, pollDelay } from "@/lib/poll";
import { shrinkForUpload } from "@/lib/shrink";

export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export type ProbeStatus = "ok" | "error";

export type Readiness = {
  status: "ok" | "degraded";
  version: string;
  env: string;
  checks: Record<
    string,
    { status: ProbeStatus; latency_ms: number; detail?: string }
  >;
};

export type ItemStatus = "done" | "in_progress" | "partial" | "planned";

export type StatusItem = {
  id: string;
  name: string;
  release: string;
  phase?: string;
  status: ItemStatus;
  note?: string;
};

export type Release = { id: string; title: string; window: string };

export type BuildStatus = {
  api_version: string;
  totals: Record<string, number>;
  note: string;
  releases: Release[];
  foundation: StatusItem[];
  modules: StatusItem[];
};

export type DatabaseStatus =
  | { reachable: false; error: string }
  | {
      reachable: true;
      migration_revision: string | null;
      session_role: string;
      session_is_superuser: boolean;
      tables: string[];
      tenant_scoped_tables: string[];
      rls_protected_tables: string[];
      unprotected_tables: string[];
      enforced: boolean;
    };

export type MjmlError = { line: number; message: string; tagName: string };

export type RenderResult = {
  ok: boolean;
  errors: MjmlError[];
  html_bytes: number;
  responsive: boolean;
  html: string;
};

export type VectorStats = {
  tenant_id: string;
  collection: string;
  chunks: number;
  embedding_model: string;
  dimensions: number;
  distance: string;
};

export type VectorMatch = {
  id: string;
  similarity: number;
  distance: number;
  content_type: string | null;
  text: string;
};

export type VectorQueryResult = {
  query: string;
  tenant_id: string;
  matches: VectorMatch[];
};

export type AiStatus = {
  configured: boolean;
  model: string;
  hint: string | null;
};

export type AiPing = {
  text: string;
  model: string;
  input_tokens: number;
  output_tokens: number;
};

export type TaskAccepted = { task_id: string; state: string };

export type TaskResult = {
  task_id: string;
  state: string;
  ready: boolean;
  result: { status: string; echo: string } | null;
};

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }

  get isUnauthenticated(): boolean {
    return this.status === 401;
  }

  /** The API never answered — as opposed to answering badly. Status 0 is our
   *  own marker for that, since no HTTP status exists for "no response". */
  get isUnreachable(): boolean {
    return this.status === 0;
  }
}

/** Pydantic reports field errors as objects; our own validation as plain strings. */
function readDetail(body: unknown, fallback: string): string {
  if (!body || typeof body !== "object" || !("detail" in body)) return fallback;
  const detail = (body as { detail: unknown }).detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) =>
        typeof item === "string"
          ? item
          : String((item as { msg?: unknown }).msg ?? JSON.stringify(item)),
      )
      .join(" · ");
  }
  return fallback;
}

/** Options that change how a call is retried rather than what it sends. */
type RequestOptions = {
  /** Set when the body already carries a `request_key` the API de-duplicates
   *  on, which is what makes resending the POST free rather than dangerous.
   *
   *  The key travels in the payload, not a header — `POST /messages/{id}/build`
   *  reads `request_key` off the JSON body — so this flag only asserts that the
   *  caller put it there. Declaring it without sending it would turn a
   *  four-minute model call into four of them. */
  requestKey?: string;
  /** Sign-in, which is safe to resend because it only re-sends credentials. */
  isLogin?: boolean;
};

async function request<T>(
  path: string,
  init?: RequestInit,
  options: RequestOptions = {},
): Promise<T> {
  const method = (init?.method ?? "GET").toUpperCase();
  const kind = classify({ method, requestKey: options.requestKey, isLogin: options.isLogin });

  let response: Response;
  try {
    response = await withRetry(
      () =>
        fetch(`${API_BASE}${path}`, {
          ...init,
          headers: { "content-type": "application/json", ...init?.headers },
          // The API issues an httpOnly session cookie, so the session is never
          // readable by page scripts. localhost:3000 and localhost:8000 are the same
          // site (ports do not change the site), so a SameSite=Lax cookie is sent.
          credentials: "include",
          cache: "no-store",
        }),
      {
        kind,
        endpoint: path,
        method,
        onRetry: (event) =>
          reportHandled(describe(event), {
            level: event.willRetry ? "warning" : "error",
            // Tags must stay low-cardinality, so the path is not one: it
            // carries workspace and message ids. It goes in `extra`, which is
            // unindexed.
            tags: {
              area: "api",
              kind: event.kind,
              outcome: event.willRetry ? "retrying" : "exhausted",
            },
            extra: event,
          }),
      },
    );
  } catch {
    // Only a transport failure reaches here — anything with a status code
    // resolves, however bad the status. So the API is not reachable at all,
    // which is a different problem from a 5xx and worth saying plainly.
    throw new ApiError(`Cannot reach the API at ${API_BASE}`, 0);
  }

  const body = (await response.json().catch(() => null)) as unknown;

  if (!response.ok && response.status !== 503) {
    throw new ApiError(readDetail(body, response.statusText), response.status);
  }

  return body as T;
}

// 503 is an expected answer here: it means "reachable, but a dependency is down".
export const getReadiness = () => request<Readiness>("/health/ready");

export const getBuildStatus = () => request<BuildStatus>("/status/modules");

export type RuntimeStatus = {
  code: {
    started_at: string;
    newest_source_at: string | null;
    stale: boolean;
    hint: string;
    /** The deployed commit, short. Null on a laptop, where nothing sets it. */
    commit: string | null;
  };
  queue: {
    reachable: boolean;
    healthy: boolean;
    workers: string[];
    depth: Record<string, number>;
    backlog: number;
    warn_above: number;
    note: string;
  };
};

export const getRuntimeStatus = () => request<RuntimeStatus>("/status/runtime");

export const getDatabaseStatus = () =>
  request<DatabaseStatus>("/status/database");

export const renderSampleEmail = (mjml?: string) =>
  request<RenderResult>("/dev/mjml/render", {
    method: "POST",
    body: JSON.stringify(mjml ? { mjml } : {}),
  });

export const getVectorStats = () => request<VectorStats>("/dev/vectors/stats");

export const seedVectors = () =>
  request<VectorStats & { chunks_written: number }>("/dev/vectors/seed", {
    method: "POST",
  });

export const queryVectors = (query: string, topK = 3) =>
  request<VectorQueryResult>("/dev/vectors/query", {
    method: "POST",
    body: JSON.stringify({ query, top_k: topK }),
  });

export const dropVectors = () =>
  request<{ dropped: string }>("/dev/vectors", { method: "DELETE" });

export const getAiStatus = () => request<AiStatus>("/dev/ai/status");

export const pingAi = () => request<AiPing>("/dev/ai/ping", { method: "POST" });

export const enqueuePing = (payload: string) =>
  request<TaskAccepted>(
    `/dev/tasks/ping?payload=${encodeURIComponent(payload)}`,
    { method: "POST" },
  );

export const getTask = (taskId: string) =>
  request<TaskResult>(`/dev/tasks/${taskId}`);

// ------------------------------------------------------------------ accounts

export type Me = {
  user: {
    id: string;
    email: string;
    full_name: string | null;
    email_verified: boolean;
    created_at: string;
  };
  workspaces: {
    id: string;
    name: string;
    slug: string;
    timezone: string;
    role: MemberRole;
    /** Built from a brand's public pages; can never send email. */
    sandbox?: boolean;
  }[];
  /** Whether this account may see the operator dashboard. From configuration,
   *  so nothing in the database can grant it. */
  platform_admin?: boolean;
};

export type MemberRole = "owner" | "admin" | "editor" | "viewer";

export const ROLE_ORDER: MemberRole[] = ["viewer", "editor", "admin", "owner"];

export type RegisterResult = {
  user: Me["user"];
  next: string;
  dev_hint: string | null;
  dev_verification_token: string | null;
};

export type Member = {
  user_id: string;
  email: string | null;
  full_name: string | null;
  role: MemberRole;
  joined_at: string;
};

export type Invitation = {
  id: string;
  email: string;
  role: MemberRole;
  expires_at: string;
};

export type AuditEntry = {
  action: string;
  target: string | null;
  actor_user_id: string | null;
  meta: Record<string, unknown>;
  at: string;
};

export const getMe = () => request<Me>("/auth/me");

export const register = (body: {
  email: string;
  password: string;
  full_name?: string;
  workspace_name?: string;
  /** The brand's website. Creates the first workspace and reads the site. */
  website?: string;
}) =>
  request<RegisterResult>("/auth/register", {
    method: "POST",
    body: JSON.stringify(body),
  });

/** Whether "Continue with Google" is set up; `client_id` is null when not. */
export const getGoogleSignIn = () =>
  request<{ client_id: string | null }>("/auth/google");

/** Sign in, or create an account, with what Google's button handed back. */
export const googleSignIn = (credential: string, website?: string) =>
  request<{ user: Me["user"]; created: boolean }>("/auth/google", {
    method: "POST",
    body: JSON.stringify({ credential, website }),
  });

export const verifyEmail = (token: string) =>
  request<{ user: Me["user"] }>("/auth/verify-email", {
    method: "POST",
    body: JSON.stringify({ token }),
  });

export const login = (email: string, password: string) =>
  request<{ user: Me["user"] }>(
    "/auth/login",
    {
      method: "POST",
      body: JSON.stringify({ email, password }),
    },
    // Safe to send twice: a second attempt re-sends the same credentials and
    // either issues a session or rejects them, exactly as the first would.
    { isLogin: true },
  );

export const logout = () =>
  request<{ status: string }>("/auth/logout", { method: "POST" });

export const deleteAccount = () =>
  request<{
    status: string;
    workspaces_deleted: number;
    memberships_removed: number;
  }>("/auth/me", { method: "DELETE" });

// ---------------------------------------------------------------- workspaces

export const createWorkspace = (name: string, timezone = "UTC") =>
  request<Me["workspaces"][number]>("/workspaces", {
    method: "POST",
    body: JSON.stringify({ name, timezone }),
  });

export const updateWorkspace = (
  id: string,
  body: { name?: string; timezone?: string },
) =>
  request<Me["workspaces"][number]>(`/workspaces/${id}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });

export const getMembers = (id: string) =>
  request<Member[]>(`/workspaces/${id}/members`);

export const setMemberRole = (id: string, userId: string, role: MemberRole) =>
  request<{ status: string }>(`/workspaces/${id}/members/${userId}`, {
    method: "PATCH",
    body: JSON.stringify({ role }),
  });

export const removeMember = (id: string, userId: string) =>
  request<{ status: string }>(`/workspaces/${id}/members/${userId}`, {
    method: "DELETE",
  });

export const getInvitations = (id: string) =>
  request<Invitation[]>(`/workspaces/${id}/invitations`);

export const inviteMember = (id: string, email: string, role: MemberRole) =>
  request<{
    invitation: Invitation;
    /** True when this replaced an invitation that was still open. */
    resent?: boolean;
    /** The link the email carries, for sending by hand if it does not arrive. */
    invite_link?: string;
    dev_invitation_token: string | null;
  }>(`/workspaces/${id}/invitations`, {
    method: "POST",
    body: JSON.stringify({ email, role }),
  });

export const withdrawInvitation = (id: string, invitationId: string) =>
  request<{ status: string; email: string }>(
    `/workspaces/${id}/invitations/${invitationId}`,
    { method: "DELETE" },
  );

export const acceptInvitation = (token: string) =>
  request<{
    status: string;
    workspace: { id: string; name: string };
    role: MemberRole;
  }>("/invitations/accept", {
    method: "POST",
    body: JSON.stringify({ token }),
  });

export const previewInvitation = (token: string) =>
  request<{
    email: string;
    role: MemberRole;
    workspace: string | null;
    expires_at: string;
  }>("/invitations/preview", {
    method: "POST",
    body: JSON.stringify({ token }),
  });

export const getAudit = (id: string) =>
  request<AuditEntry[]>(`/workspaces/${id}/audit`);

// -------------------------------------------------------------------- Shopify

export type ShopifyStore = {
  id: string;
  shop_domain: string;
  shop_name: string | null;
  currency: string | null;
  scopes: string[];
  connected: boolean;
  installed_at: string | null;
  last_sync_at: string | null;
};

export type ShopifyStatus = {
  configured: boolean;
  public_url_set: boolean;
  ready: boolean;
  redirect_uri: string;
  scopes: string[];
  api_version: string;
  stores: ShopifyStore[];
  hint: string | null;
};

export const getShopifyStatus = (workspaceId: string) =>
  request<ShopifyStatus>(`/workspaces/${workspaceId}/shopify/status`);

export const beginShopifyInstall = (workspaceId: string, shop: string) =>
  request<{ authorize_url: string; shop_domain: string }>(
    `/workspaces/${workspaceId}/shopify/install`,
    { method: "POST", body: JSON.stringify({ shop }) },
  );

export const disconnectShopifyStore = (workspaceId: string, storeId: string) =>
  request<{ status: string; shop_domain: string }>(
    `/workspaces/${workspaceId}/shopify/stores/${storeId}`,
    { method: "DELETE" },
  );

export type ImportedData = {
  counts: { contacts: number; events: number; products: number };
  top_contacts: {
    email: string;
    name: string | null;
    consent: string;
    orders: number;
    spent: number;
  }[];
  products: { title: string; price: number | null; status: string | null }[];
};

export const syncShopifyStore = (workspaceId: string, storeId: string) =>
  request<{ status: string; task_id: string; shop_domain: string }>(
    `/workspaces/${workspaceId}/shopify/stores/${storeId}/sync`,
    { method: "POST" },
  );

export const getImportedData = (workspaceId: string) =>
  request<ImportedData>(`/workspaces/${workspaceId}/shopify/data`);

// ---------------------------------------------------------------- Brand (M6)

export type BrandTone = "warm" | "playful" | "direct" | "luxury" | "technical";

export type BrandProfile = {
  started: boolean;
  complete: boolean;
  what_you_sell: string | null;
  audience: string | null;
  tone: BrandTone | null;
  never_say: string | null;
  voice_notes: string | null;
  logo_url: string | null;
  brand_colors: string[];
  /** What the last crawl read off the storefront outside its pages' text.
   *  Empty until a crawl has run, so every field is optional. */
  site_facts: SiteFacts;
  /** The merchant's own version of a list Sendox observed. A key that is
   *  absent means Sendox's reading is in use. Optional: an older API omits it. */
  corrections?: Partial<Record<BrandCorrectable, string[]>>;
  /** How the brand addresses its customers: what an email signs itself with,
   *  what language it writes in, what currency it prices in. Read off the
   *  shop and correctable. Optional: an older API omits it. */
  addressing?: Addressing;
  completed_at: string | null;
};

export type Addressing = {
  display_name: string | null;
  sender_name: string | null;
  sender_email: string | null;
  footer_text: string | null;
  language: string | null;
  currency: string | null;
  /** Where each value came from: "merchant", "platform", "structured",
   *  "document", "catalogue". */
  sources: Record<string, string>;
  /** What the merchant set themselves, so the screen can tell their answer
   *  from ours. */
  yours: {
    display_name: string | null;
    sender_name: string | null;
    sender_email: string | null;
    footer_text: string | null;
    language: string | null;
    currency: string | null;
  };
};

export type BrandCorrectable = "usps" | "voice_markers" | "vocabulary";

/** A page the crawl found that an email or a footer may link to. */
export type SitePageLink = { url: string; label: string; found: string };

export type SiteFacts = {
  name?: string;
  description?: string;
  headline?: string;
  announcements?: string[];
  /** Announcements that are a promotion: true when read, perhaps not now. */
  promotions?: string[];
  navigation?: string[];
  socials?: Record<string, string>;
  logo_url?: string;
  /** Where each of the above was read from, in words. */
  sources?: Record<string, string>;
  pages?: Record<string, SitePageLink>;
  /** How many pages were read, by what each is for. */
  read?: Record<string, number>;
  coverage?: { found: string[]; missing: string[] };
  read_at?: string;
  /** The typefaces the theme states, resolved to ones an email can use.
   *  `wanted` is the brand's own face when that could not be used. */
  fonts?: Record<
    string,
    { family: string; fallback: string; google_href: string | null; wanted: string }
  >;
  /** The site's logo is vector code in the page, so there was no image file
   *  to copy. */
  logo_is_inline_svg?: boolean;
};

/** Every field optional: the wizard saves one step at a time, and a field left
 *  out must be left alone rather than cleared. */
export type BrandProfilePatch = Partial<
  Pick<
    BrandProfile,
    | "what_you_sell"
    | "audience"
    | "tone"
    | "never_say"
    | "voice_notes"
    | "logo_url"
  >
> & {
  brand_colors?: string[];
  /** How the brand addresses its customers. An empty string clears the
   *  correction and puts what was read off the shop back. */
  display_name?: string;
  sender_name?: string;
  sender_email?: string;
  footer_text?: string;
  language?: string;
  currency?: string;
};

/** A list replaces Sendox's reading; null puts the reading back. */
export type BrandCorrections = Partial<Record<BrandCorrectable, string[] | null>>;

export type BrandPage = {
  id: string;
  url: string;
  title: string;
  kind: string;
  /** What the page is for (about, shipping, returns…). Null for a page read
   *  before the crawl was planned. */
  role: string | null;
  word_count: number;
  images: string[];
  included: boolean;
  preview: string;
  crawled_at: string;
};

export type BrandPages = {
  pages: BrandPage[];
  counts: { pages: number; included: number; words: number; images: number };
};

export const getBrandProfile = (workspaceId: string) =>
  request<BrandProfile>(`/workspaces/${workspaceId}/brand/profile`);

export const saveBrandProfile = (
  workspaceId: string,
  patch: BrandProfilePatch & { corrections?: BrandCorrections },
) =>
  request<{ complete: boolean; completed_at: string | null }>(
    `/workspaces/${workspaceId}/brand/profile`,
    { method: "PUT", body: JSON.stringify(patch) },
  );

// ---------------------------------------------------------------- brand kit

export type KitPalette = {
  primary: string;
  on_primary: string;
  on_primary_muted: string;
  on_primary_faint: string;
  text: string;
  body: string;
  muted: string;
  faint: string;
  bg: string;
  canvas: string;
  tile: string;
  sale: string;
  was: string;
  swatch_border: string;
  button_bg: string;
  button_text: string;
};

export type KitType = {
  family: string;
  fallback: string;
  google_href: string | null;
  heading_family: string | null;
  heading_fallback: string | null;
  heading_google_href: string | null;
  heading_italic: boolean;
  heading_tracking: string;
  hero_size: string;
  hero_size_mobile: string;
  hero_line_height: string;
  hero_tracking: string;
  heading_size: string;
  heading_line_height: string;
  body_size: string;
  body_line_height: string;
  meta_size: string;
  eyebrow_size: string;
  eyebrow_tracking: string;
};

export type KitButton = {
  radius: string;
  inner_padding: string;
  font_size: string;
  font_weight: string;
  letter_spacing: string;
  uppercase: boolean;
  closing_radius: string;
  closing_inner_padding: string;
};

export type KitUsp = { lead: string; detail: string; glyph: string };
export type KitFooterLink = { label: string; url: string };

/** Every value an email block is allowed to read. Mirrors `design/kit.py`. */
export type BrandKit = {
  name: string;
  logo_url: string | null;
  logo_on_dark_url: string | null;
  logo_width: string;
  site_url: string;
  colors: KitPalette;
  type: KitType;
  button: KitButton;
  announcement: string;
  usps: KitUsp[];
  footer_links: KitFooterLink[];
  footer_note: string;
  legal: string;
  swatch_map: Record<string, string>;
  voice: string;
};

/** Sparse: only what a person changed. */
export type BrandKitOverrides = Partial<
  Omit<BrandKit, "colors" | "type" | "button">
> & {
  colors?: Partial<KitPalette>;
  type?: Partial<KitType>;
  button?: Partial<KitButton>;
};

/** The merged kit, and the two layers it was merged from. */
/** Where one derived colour came from.
 *
 *  `observed` was read off the storefront, and `source` is the variable or
 *  selector it was read from. `inferred` was worked out from something that
 *  was, and `source` says from what. `default` is Sendox's own, because the
 *  storefront said nothing. */
export type ColourSource = {
  status: "observed" | "inferred" | "default";
  source: string;
  method?: "variable" | "rule";
  occurrences?: number;
  /** 0 to 1. Low means the stylesheet disagreed with itself. */
  confidence?: number;
  hex?: string;
};

export type BrandKitLayers = {
  kit: BrandKit;
  derived: BrandKit;
  overrides: BrandKitOverrides;
  /** Keyed by palette token. Describes the derived layer, not the
   *  merchant's changes on top of it. */
  colour_sources?: Partial<Record<keyof KitPalette, ColourSource>>;
};

export const getBrandKit = (workspaceId: string) =>
  request<BrandKitLayers>(`/workspaces/${workspaceId}/brand/kit`);

/** `reset` names overrides to forget, as `colors.sale` or `announcement`. */
export const saveBrandKit = (
  workspaceId: string,
  overrides: Record<string, unknown>,
  reset: string[],
) =>
  request<BrandKitLayers>(`/workspaces/${workspaceId}/brand/kit`, {
    method: "PATCH",
    body: JSON.stringify({ overrides, reset }),
  });

/** Re-derive from the storefront. A merchant's own changes survive it. */
export const refreshBrandKit = (workspaceId: string) =>
  request<BrandKitLayers>(`/workspaces/${workspaceId}/brand/kit/refresh`, {
    method: "POST",
  });

// ------------------------------------------------------------ brand pictures

/** Where an email can put a picture. A hero takes a scene; a product block
 *  takes a product shot; a graphic has its own lettering and gets no more. */
export type PictureShot = "scene" | "product" | "detail" | "graphic";

export type BrandPicture = {
  id: string;
  /** Where the picture lives — the shop's own CDN. Sendox keeps the link. */
  url: string;
  name: string;
  source: string;
  shot: PictureShot;
  subject: string | null;
  mood: string | null;
  width: number;
  height: number;
  orientation: string;
  pinned: boolean;
  excluded: boolean;
};

export type BrandPictures = {
  pictures: BrandPicture[];
  counts: {
    usable: number;
    scenes: number;
    products: number;
    described: number;
    excluded: number;
  };
};

export const getBrandPictures = (workspaceId: string) =>
  request<BrandPictures>(`/workspaces/${workspaceId}/brand/pictures`);

export const addBrandPicture = (workspaceId: string, url: string) =>
  request<{ picture: BrandPicture }>(`/workspaces/${workspaceId}/brand/pictures`, {
    method: "POST",
    body: JSON.stringify({ url }),
  });

export const updateBrandPicture = (
  workspaceId: string,
  pictureId: string,
  patch: Partial<Pick<BrandPicture, "pinned" | "excluded" | "shot">> & { subject?: string },
) =>
  request<{ picture: BrandPicture }>(
    `/workspaces/${workspaceId}/brand/pictures/${pictureId}`,
    { method: "PATCH", body: JSON.stringify(patch) },
  );

/** Queued: collecting downloads and measures up to a hundred images. */
export const refreshBrandPictures = (workspaceId: string) =>
  request<{ status: string; task_id: string }>(
    `/workspaces/${workspaceId}/brand/pictures/refresh`,
    { method: "POST" },
  );

/* ------------------------------------------------- colourway colours
 *
 *  Shopify names a variant's colour and never gives a hex, so each colour is
 *  read off that colourway's own photograph. Some photographs do not answer —
 *  a shot of a made bed came back brown for a colour called "Sky" — so each
 *  carries how sure we are, and the merchant can say what it really is.
 */

export type ColourwayColour = {
  colour: string;
  product: string;
  hex: string | null;
  confidence: number;
  source: "sampled" | "merchant" | null;
  note: string | null;
  /** Whether this may be drawn as a dot. Below the bar the email shows the
   *  colour's name instead, because a dot in the wrong colour tells a
   *  customer something false. */
  trusted: boolean;
  image_url: string | null;
};

export type ColourwayFamilies = {
  families: { family: string; colours: ColourwayColour[] }[];
  counts: { colours: number; trusted: number };
};

export const getBrandSwatches = (workspaceId: string) =>
  request<ColourwayFamilies>(`/workspaces/${workspaceId}/brand/swatches`);

export const setBrandSwatch = (workspaceId: string, colour: string, hex: string) =>
  request<{ colour: string; hex: string; rows: number }>(
    `/workspaces/${workspaceId}/brand/swatches`,
    { method: "PUT", body: JSON.stringify({ colour, hex }) },
  );

/** Queued: one image per colourway, a second apart. */
export const refreshBrandSwatches = (workspaceId: string) =>
  request<{ status: string; task_id: string }>(
    `/workspaces/${workspaceId}/brand/swatches/refresh`,
    { method: "POST" },
  );

export const getBrandPages = (workspaceId: string) =>
  request<BrandPages>(`/workspaces/${workspaceId}/brand/pages`);

export const getBrandPage = (workspaceId: string, pageId: string) =>
  request<BrandPage & { text: string }>(
    `/workspaces/${workspaceId}/brand/pages/${pageId}`,
  );

export const setBrandPageExcluded = (
  workspaceId: string,
  pageId: string,
  excluded: boolean,
) =>
  request<{ id: string; included: boolean; reindex_required: boolean }>(
    `/workspaces/${workspaceId}/brand/pages/${pageId}/exclusion`,
    { method: "POST", body: JSON.stringify({ excluded }) },
  );

// ------------------------------------------------- Brand analysis (M7 FE-4/5)

export type BrandAnalysisBody = {
  positioning?: string | null;
  sells?: string[];
  does_not_sell?: string[];
  price_positioning?: {
    summary?: string;
    low?: number;
    high?: number;
    typical?: number;
  };
  product_themes?: string[];
  audience?: string | null;
  tone?: string | null;
  voice_markers?: string[];
  usps?: string[];
  vocabulary?: string[];
  evidence?: Record<string, string[]>;
  contradictions?: string[];
  confidence?: "high" | "medium" | "low";
  confidence_reason?: string;
};

export type BrandAnalysisVersion = {
  version: number;
  generated_at: string;
  model: string;
  current: boolean;
};

export type BrandAnalysisResult =
  | { generated: false; versions: BrandAnalysisVersion[] }
  | {
      generated: true;
      version: number;
      generated_at: string;
      model: string;
      input_tokens: number;
      output_tokens: number;
      analysis: BrandAnalysisBody;
      sources: {
        counts?: Record<string, number>;
        products_shown?: number;
        pages_shown?: number;
        used_merchant_answers?: boolean;
        missing?: string[];
      };
      prompt: string;
      versions: BrandAnalysisVersion[];
    };

export const getBrandAnalysis = (workspaceId: string) =>
  request<BrandAnalysisResult>(`/workspaces/${workspaceId}/brand/analysis`);

export const startBrandAnalysis = (workspaceId: string) =>
  request<{ status: string; task_id: string }>(
    `/workspaces/${workspaceId}/brand/analysis`,
    { method: "POST" },
  );

export const restoreBrandAnalysis = (workspaceId: string, version: number) =>
  request<{ version: number; current: boolean }>(
    `/workspaces/${workspaceId}/brand/analysis/${version}/restore`,
    { method: "POST" },
  );

/* ------------------------------------------------------------------ messages
 *
 * What the Copywriting Agent wrote (M10), and the prompt that produced it (M8).
 * `*_preview` fields are the copy with every personalisation token resolved to
 * its fallback — the version worth reviewing, because it is what the part of
 * the list we know least about receives.
 */

export type MessageWarning = string;

export type MessageSummary = {
  id: string;
  status:
    | "draft"
    | "validating"
    | "needs_review"
    | "approved"
    | "rejected"
    | "failed";
  channel: "email" | "sms" | "whatsapp";
  goal: string;
  subject: string | null;
  subject_count: number;
  warnings: MessageWarning[];
  model: string;
  generated_at: string | null;
  /** List only. How its newest check came out; null if never checked. */
  created_at?: string | null;
  checks?: {
    verdict: "clean" | "review" | "confirm" | "blocked" | "incomplete";
    confidence: number;
    blockers: number;
    warnings: number;
  } | null;
  /** List only. Its newest send; null if it has never been sent. */
  send?: {
    status: string;
    total: number;
    sent: number;
    at: string;
    open_rate: number | null;
    click_rate: number | null;
  } | null;
};

export type MessageBody = {
  hook: string;
  value: string;
  proof: string;
  close: string;
};

export type MessageDetail = MessageSummary & {
  subject_variants: string[];
  subject_previews: string[];
  preheader: string;
  preheader_preview: string;
  body: MessageBody;
  body_preview: MessageBody;
  cta: { label: string; url: string | null };
  tokens_used: string[];
  sources: string[];
  notes: string;
  prompt_log_id: string | null;
};

export type PersonalisationToken = {
  name: string;
  describes: string;
  example: string;
  suggested_fallback: string;
  write_as: string;
};

export type PromptTemplateInfo = {
  id: string;
  version: number;
  purpose: string;
  slots: string[];
};

export type EmailLayoutInfo = {
  id: string;
  version: number;
  purpose: string;
  suits: string;
  product_slots: number;
};

export type MessageList = {
  ready: boolean;
  tokens: PersonalisationToken[];
  templates: PromptTemplateInfo[];
  layouts: EmailLayoutInfo[];
  /** Contacts who have agreed to email: who a send would reach today. */
  audience?: number;
  messages: MessageSummary[];
};

export type RetrievedChunk = {
  id: string;
  similarity: number;
  source: string;
  kind: string | null;
};

export type PromptRecord = {
  id: string;
  agent: string;
  template: { id: string; version: number };
  status: string;
  error: string | null;
  attempts: number;
  system: string;
  prompt: string;
  response: string;
  model: string;
  tokens: {
    estimated: number;
    budget: number | null;
    input: number;
    output: number;
  };
  latency_ms: number;
  retrieval: {
    query: string;
    threshold: number;
    considered: number;
    kept: number;
    below_threshold: number;
    duplicate_sources: number;
    knowledge_base_empty: boolean;
    chunks: RetrievedChunk[];
  };
  trimmed: RetrievedChunk[];
  started_at: string | null;
  finished_at: string | null;
};

export const getMessages = (workspaceId: string) =>
  request<MessageList>(`/workspaces/${workspaceId}/messages`);

export const getMessage = (workspaceId: string, messageId: string) =>
  request<MessageDetail>(`/workspaces/${workspaceId}/messages/${messageId}`);

export const getMessagePrompt = (workspaceId: string, messageId: string) =>
  request<PromptRecord>(
    `/workspaces/${workspaceId}/messages/${messageId}/prompt`,
  );

/** The one thing the API will ask before writing a sale email.
 *
 *  A brief that promises money off and names no figure, against a catalogue
 *  with nothing marked down, leaves the copywriter to invent a number. The
 *  API answers 200 with this instead of writing, and the merchant either
 *  states their offer or says to write without one.
 */
export type OfferQuestion = {
  field: string;
  ask: string;
  why: string;
};

export type WriteOutcome =
  | { kind: "draft"; draft: MessageDetail }
  | { kind: "question"; question: OfferQuestion };

/** What the merchant answered, if they have been asked. */
export type OfferAnswer = {
  discount?: string;
  withoutFigures?: boolean;
};

export const writeMessage = async (
  workspaceId: string,
  goal: string,
  productTitles: string[] = [],
  answer: OfferAnswer = {},
): Promise<WriteOutcome> => {
  const body = await request<MessageDetail & { question?: OfferQuestion }>(
    `/workspaces/${workspaceId}/messages`,
    {
      method: "POST",
      body: JSON.stringify({
        goal,
        product_titles: productTitles,
        discount: answer.discount ?? null,
        without_figures: answer.withoutFigures ?? false,
      }),
    },
  );
  // Checked on `question` rather than on `status`, which a draft also has.
  return body.question
    ? { kind: "question", question: body.question }
    : { kind: "draft", draft: body as MessageDetail };
};

/* ------------------------------------------------------------------- renders
 *
 * What the Design Agent built from a draft (M11). `html` is the email as an
 * inbox receives it, with personalisation already resolved to fallbacks — the
 * same version the copy preview shows, for the same reason.
 */

export type RenderedProduct = {
  title: string;
  price: string;
  url: string | null;
  image_url: string | null;
};

export type PlannedSection = {
  block: string;
  purpose: string;
  /** A library slug and the element taken from it, or "original". */
  borrowed_from?: { reference?: string; element?: string };
  why?: string;
  products?: string[];
};

export type DesignPlan = {
  idea?: string;
  sections?: PlannedSection[];
  single_reference_reason?: string;
};

export type EmailRenderDetail = {
  id: string;
  /** The draft this was built from. */
  message_id: string;
  version: number;
  layout: { id: string; version: number };
  chosen_by: "agent" | "rule" | "merchant";
  reason: string;
  confidence: string;
  html: string;
  text: string;
  mjml: string;
  html_bytes: number;
  /** What the Design Agent applied, with provenance.
   *
   *  Every field is optional because the column's default is an empty object:
   *  a render written by anything other than the designer — a fixture, a
   *  migration, a future caller — has no styling, and a type that promised
   *  otherwise took the whole Messages page down with it.
   */
  styling: {
    brand_name?: string;
    primary?: string;
    primary_text?: string;
    logo_url?: string | null;
    font_stack?: string;
    sources?: Record<string, string>;
    cta_contrast?: number;
  };
  products: RenderedProduct[];
  warnings: string[];
  /** The design the agent produced, when it designed one.
   *
   *  Empty for a render from the old fixed-layout path, which is how the UI
   *  knows whether there is a design to show rather than guessing from the
   *  layout id.
   */
  design_plan: DesignPlan | Record<string, never>;
  /** Every library entry the agent was shown, in the order it saw them —
   *  the moodboard, not only what it admits borrowing from. */
  inspirations: string[];
  prompt_log_id: string | null;
  /** The validation of *this* build, where there is one. A render with none
   *  was built before checking became part of building. */
  validation_id: string | null;
  rendered_at: string | null;
};

/** The built email as a page of its own, for opening in a new tab.
 *
 *  A plain URL rather than a fetch: the session is an httpOnly cookie and
 *  `SameSite=Lax` sends it on a top-level navigation, which is exactly what
 *  clicking a link is. The API serves it under a `Content-Security-Policy:
 *  sandbox` header, so the email cannot reach that cookie.
 */
export const renderViewUrl = (workspaceId: string, messageId: string) =>
  `${API_BASE}/workspaces/${workspaceId}/messages/${messageId}/render/view`;

export const getRender = (workspaceId: string, messageId: string) =>
  request<{ render: EmailRenderDetail | null }>(
    `/workspaces/${workspaceId}/messages/${messageId}/render`,
  );

/** The synchronous render. Kept for scripts and for the fixed-layout path.
 *
 *  Not what the Build button uses any more: the composer takes two to seven
 *  minutes, and a request held open that long is cut by Railway's proxy
 *  before it finishes. The connection dies with no response headers, so the
 *  browser reports a CORS failure on an endpoint whose CORS is correct —
 *  which is what "Build the email" was failing with. Use `buildMessage`. */
export const renderMessage = (
  workspaceId: string,
  messageId: string,
  layout?: string,
) =>
  request<EmailRenderDetail>(
    `/workspaces/${workspaceId}/messages/${messageId}/render`,
    {
      method: "POST",
      body: JSON.stringify({ layout: layout ?? null }),
    },
  );

/* -------------------------------------------------------------------- jobs
 *
 * Work the browser waits for without holding a connection open.
 */

export type JobState = "queued" | "running" | "done" | "failed";

export type Job = {
  id: string;
  kind: string;
  state: JobState;
  settled: boolean;
  /** True for a job still "running" long after anything could be. */
  stalled: boolean;
  request: Record<string, unknown>;
  result: Record<string, unknown>;
  error: string | null;
  created_at: string | null;
  finished_at: string | null;
};

/** Start a build and get a job back immediately.
 *
 *  `requestKey` makes a resend free rather than dangerous: a double-click, or
 *  a retry after a dropped connection, arrives with the same key and gets the
 *  same job instead of a second seven-minute model call. It travels in the
 *  body, which is where the API reads it, and the flag on the third argument
 *  is what tells the client the POST is safe to retry at all. */
export const buildMessage = (
  workspaceId: string,
  messageId: string,
  options: { layout?: string; requestKey: string },
) =>
  request<Job>(
    `/workspaces/${workspaceId}/messages/${messageId}/build`,
    {
      method: "POST",
      body: JSON.stringify({
        layout: options.layout ?? null,
        request_key: options.requestKey,
      }),
    },
    { requestKey: options.requestKey },
  );

export const getJob = (workspaceId: string, jobId: string) =>
  request<Job>(`/workspaces/${workspaceId}/jobs/${jobId}`);

/** Wait for a job to settle, reporting each state change.
 *
 *  Resolves with the finished job whether it succeeded or failed — a failed
 *  build is an answer, not an exception. It throws only when the job cannot
 *  be read at all, which the caller shows as "cannot reach the API".
 */
export async function waitForJob(
  workspaceId: string,
  jobId: string,
  onState?: (job: Job) => void,
  options: { timeoutMs?: number } = {},
): Promise<Job> {
  // Ten minutes: longer than the slowest build observed, and short enough
  // that a stuck job eventually says so instead of spinning forever.
  const deadline = Date.now() + (options.timeoutMs ?? JOB_TIMEOUT_MS);

  for (let attempt = 0; ; attempt += 1) {
    const job = await getJob(workspaceId, jobId);
    onState?.(job);
    if (job.settled) return job;
    if (job.stalled || Date.now() > deadline) {
      return { ...job, state: "failed", settled: true, error: job.error ?? "This build stopped responding." };
    }
    await new Promise((resolve) => setTimeout(resolve, pollDelay(attempt)));
  }
}

/* --------------------------------------------------------------- validation
 *
 * What the approval layer found (M12). `approvable` is the server's word on
 * whether a person may clear this for sending; the UI shows it rather than
 * recomputing it from the findings, because the rules that produced it are
 * the ones the approver is being asked to stand behind.
 */

export type ValidationFinding = {
  check: "claim" | "spam" | "compliance" | "voice" | "structure";
  /** `confirm` is "please confirm": a claim nobody gave us, waiting on the
   *  merchant to say it is true or take it out. */
  severity: "blocker" | "confirm" | "warning" | "note";
  summary: string;
  detail: string;
  quote: string;
  where: string;
  kind?: string;
};

export type ExtractedClaim = {
  text: string;
  kind: string;
  where: string;
  subject: string;
};

export type ValidationDetail = {
  id: string;
  version: number;
  verdict: "clean" | "review" | "confirm" | "blocked" | "incomplete";
  approvable: boolean;
  confidence: number;
  scores: { claims: number; spam: number; voice: number };
  weights: { claims: number; spam: number; voice: number };
  findings: ValidationFinding[];
  claims: ExtractedClaim[];
  voice: {
    score: number | null;
    baseline: number | null;
    ratio: number | null;
    neighbours: { source: string; similarity: number }[];
    note: string;
  };
  checks_run: string[];
  checks_skipped: string[];
  prompt_log_id: string | null;
  approved_at: string | null;
  rejected_at: string | null;
  decision_note: string;
  model: string;
};

/* ----------------------------------------------- what the design critic saw
 *
 *  Rounds, oldest first. Looking happens on its own queue a minute or two
 *  behind the build, so an empty list is the normal state of a fresh render
 *  rather than an error.
 */

export type ReviewRound = {
  round: number;
  total: number;
  passed: boolean;
  scores: Record<string, number>;
  findings: {
    criterion: string;
    score: number;
    note: string;
    repair: string;
    /** fixed, explained or open. Absent on reviews stored before states existed. */
    status?: "fixed" | "explained" | "open";
  }[];
  /** What was actually changed before the next round, in words. */
  repairs: string[];
  /** Why there is no score, when there is none. */
  note: string;
  shots: {
    /** Where the photograph is stored, or null if it could not be kept. */
    url: string | null;
    width: number;
    height: number;
    overflow: number;
    gaps: { after: number; pixels: number }[];
    stretched: string[];
    wrapped_buttons: string[];
  }[];
  looked_at: string;
};

export type DesignReview = {
  render_id: string | null;
  rounds: ReviewRound[];
  best: number;
  criteria: string[];
};

export const getReview = (workspaceId: string, messageId: string) =>
  request<DesignReview>(`/workspaces/${workspaceId}/messages/${messageId}/review`);

export const getValidation = (workspaceId: string, messageId: string) =>
  request<{ validation: ValidationDetail | null }>(
    `/workspaces/${workspaceId}/messages/${messageId}/validation`,
  );

export const validateMessage = (workspaceId: string, messageId: string) =>
  request<ValidationDetail>(
    `/workspaces/${workspaceId}/messages/${messageId}/validation`,
    {
      method: "POST",
    },
  );

/** Answer one "please confirm": `confirm` makes the claim the merchant's own
 *  statement, `remove` takes its sentence out of the draft and the built
 *  email. Either way the checks run again and their result comes back. */
export const answerClaim = (
  workspaceId: string,
  messageId: string,
  answer: "confirm" | "remove",
  quote: string,
) =>
  request<ValidationDetail>(
    `/workspaces/${workspaceId}/messages/${messageId}/claims/${answer}`,
    { method: "POST", body: JSON.stringify({ quote }) },
  );

export const approveMessage = (
  workspaceId: string,
  messageId: string,
  note = "",
) =>
  request<ValidationDetail>(
    `/workspaces/${workspaceId}/messages/${messageId}/approve`,
    {
      method: "POST",
      body: JSON.stringify({ note }),
    },
  );

export const rejectMessage = (
  workspaceId: string,
  messageId: string,
  note = "",
) =>
  request<ValidationDetail>(
    `/workspaces/${workspaceId}/messages/${messageId}/reject`,
    {
      method: "POST",
      body: JSON.stringify({ note }),
    },
  );

/* ---------------------------------------------------------------- sending
 *
 * Domain authentication and the send pipeline (M16). `records` carries the
 * per-record verdict from the last check — never one boolean, because "not
 * verified" sends somebody to re-read five records and "the second CNAME is
 * proxied" sends them to the one that is wrong.
 */

export type DnsFinding = {
  kind: "CNAME" | "TXT";
  name: string;
  value: string;
  purpose: string;
  must_not_be_proxied: boolean;
  replaces: string | null;
  ok?: boolean;
  found?: string | null;
  problem?: string;
};

export type SendingDomainDetail = {
  id: string;
  domain: string;
  status: "pending" | "verified" | "failed";
  ses_verified: boolean;
  dkim_status: string;
  note: string;
  from_address: string | null;
  from_name: string | null;
  sender: string;
  records: DnsFinding[];
  last_checked_at: string | null;
  verified_at: string | null;
};

export type SesQuota = {
  max_per_day: number;
  max_per_second: number;
  sent_last_24h: number;
  remaining_today: number;
  sandbox: boolean;
  sending_enabled: boolean;
  enforcement_status: string;
};

export type SendingOverview = {
  configured: boolean;
  region: string;
  quota: SesQuota | null;
  domains: SendingDomainDetail[];
};

export type SendRunDetail = {
  id: string;
  message_id: string;
  status: "queued" | "sending" | "paused" | "sent" | "stopped" | "failed";
  sender: string;
  subject: string;
  total: number;
  sent: number;
  failed: number;
  suppressed: number;
  done: number;
  stop_reason: string;
  started_at: string | null;
  finished_at: string | null;
  sandbox?: boolean;
};

/** What the recipients of a run did with it (M17).
 *
 *  `openers` and `clickers` are people; `opens` and `clicks` are events. The
 *  distinction is not pedantry — one subscriber opening an email four times
 *  is not four opens for a merchant deciding whether a subject line worked.
 *
 *  `machine_opens` is the traffic from Gmail's image proxy, Apple's Mail
 *  Privacy Protection and corporate mail scanners, all of which fetch images
 *  on delivery with no human involved. It is reported beside the real figure
 *  rather than folded into it: including it inflates the open rate by a
 *  factor that varies with the audience's choice of mail client, so two
 *  identical campaigns would report differently.
 *
 *  The rates are computed by the API, so there is only one implementation of
 *  "which denominator" to get wrong.
 */
export type EngagementDetail = {
  delivered: number;
  opens: number;
  openers: number;
  machine_opens: number;
  clicks: number;
  clickers: number;
  open_rate: number;
  click_rate: number;
  click_to_open: number;
  links: {
    position: number;
    url: string;
    label: string;
    clicks: number;
    people: number;
  }[];
};

export const getSending = (workspaceId: string) =>
  request<SendingOverview>(`/workspaces/${workspaceId}/sending`);

export const addSendingDomain = (workspaceId: string, domain: string) =>
  request<SendingDomainDetail>(`/workspaces/${workspaceId}/sending/domains`, {
    method: "POST",
    body: JSON.stringify({ domain }),
  });

export const checkSendingDomain = (workspaceId: string, domainId: string) =>
  request<SendingDomainDetail>(
    `/workspaces/${workspaceId}/sending/domains/${domainId}/check`,
    { method: "POST" },
  );

export const setSender = (
  workspaceId: string,
  domainId: string,
  fromAddress: string,
  fromName: string,
) =>
  request<SendingDomainDetail>(
    `/workspaces/${workspaceId}/sending/domains/${domainId}`,
    {
      method: "PATCH",
      body: JSON.stringify({
        from_address: fromAddress,
        from_name: fromName || null,
      }),
    },
  );

export const removeSendingDomain = (workspaceId: string, domainId: string) =>
  request<void>(`/workspaces/${workspaceId}/sending/domains/${domainId}`, {
    method: "DELETE",
  });

export const getSendRun = (workspaceId: string, messageId: string) =>
  request<{ run: SendRunDetail | null; engagement: EngagementDetail | null }>(
    `/workspaces/${workspaceId}/sending/runs/${messageId}`,
  );

export const startSendRun = (workspaceId: string, messageId: string) =>
  request<SendRunDetail>(
    `/workspaces/${workspaceId}/sending/runs/${messageId}`,
    {
      method: "POST",
      body: JSON.stringify({ confirm: true }),
    },
  );

export const controlSendRun = (
  workspaceId: string,
  runId: string,
  action: "pause" | "resume" | "stop",
  reason = "",
) =>
  request<SendRunDetail>(
    `/workspaces/${workspaceId}/sending/runs/${runId}/${action}`,
    {
      method: "POST",
      body: action === "stop" ? JSON.stringify({ reason }) : undefined,
    },
  );

/** A campaign archetype from the shared library.
 *
 *  Global, not per workspace: these rows are written by us and identical for
 *  everyone, which is why they can be shown to every brand. `layout_id` points
 *  at one of the Design Agent's real layouts, so an archetype can be built
 *  rather than only read about.
 */
export type CampaignTemplate = {
  slug: string;
  name: string;
  goal: string;
  when_to_use: string;
  pitfall: string;
  layout_id: string;
  subject_examples: string[];
  structure: string[];
};

export const getTemplates = () =>
  request<{ templates: CampaignTemplate[] }>("/templates");

/** How far the agents have got in a sandbox workspace.
 *
 *  Derived from the artifacts rather than a status column, so it cannot drift
 *  from what actually exists and a resumed run skips what is already there.
 */
export type SandboxProgress = {
  sandbox: boolean;
  source_url: string | null;
  finished: boolean;
  done: number;
  total: number;
  message_id: string | null;
  stages: { key: string; label: string; done: boolean; detail: string }[];
};

export const getSandboxProgress = (workspaceId: string) =>
  request<SandboxProgress>(`/workspaces/${workspaceId}/sandbox`);

export const trySandboxBrand = (url: string, name?: string) =>
  request<{
    workspace: {
      id: string;
      name: string;
      sandbox: boolean;
      source_url: string;
    };
    note: string;
  }>("/sandbox/brands", {
    method: "POST",
    body: JSON.stringify({ url, name: name || null }),
  });

/** Delete a workspace and everything in it. Owner only, irreversible.
 *
 *  A real workspace needs its slug passed back as `confirm`; a sandbox does
 *  not, because it was built from public pages and exists to be discarded.
 */
export const deleteWorkspace = (workspaceId: string, confirm?: string) =>
  request<{ deleted: boolean; name: string }>(
    `/workspaces/${workspaceId}${confirm ? `?confirm=${encodeURIComponent(confirm)}` : ""}`,
    { method: "DELETE" },
  );

/** One workspace as the operator dashboard sees it.
 *
 *  The counts are read from inside each workspace's own tenant context — the
 *  dashboard does not query across tenants, because row-level security binds
 *  even the table owner and a route around it would be a second source of
 *  truth about who can see what.
 */
export type AdminTenant = {
  id: string;
  name: string;
  slug: string;
  sandbox: boolean;
  source_url: string | null;
  created_at: string;
  owners: string[];
  counts: {
    contacts: number;
    products: number;
    messages: number;
    renders: number;
    sends: number;
    tracking_events: number;
  };
  total_rows: number;
};

export const getAdminTenants = () =>
  request<{
    tenants: AdminTenant[];
    totals: {
      workspaces: number;
      sandbox: number;
      contacts: number;
      sends: number;
    };
  }>("/admin/tenants");

export const deleteAdminTenant = (id: string) =>
  request<{ deleted: boolean; name: string }>(`/admin/tenants/${id}`, {
    method: "DELETE",
  });

export type AdminTemplate = CampaignTemplate & {
  kind: string;
  notes: string;
  image_url: string | null;
  position: number;
};

export const getAdminTemplates = () =>
  request<{ templates: AdminTemplate[] }>("/admin/templates");

export const putAdminTemplate = (slug: string, body: Partial<AdminTemplate>) =>
  request<AdminTemplate>(`/admin/templates/${slug}`, {
    method: "PUT",
    body: JSON.stringify(body),
  });

export const deleteAdminTemplate = (slug: string) =>
  request<{ deleted: boolean }>(`/admin/templates/${slug}`, {
    method: "DELETE",
  });

/** Upload a design for an entry that already exists. */
/** The reference library importer: operator-only, and the API answers 404 to
 *  anyone else — so this module asks and reports rather than deciding. */
export type LibraryFlag = { code: string; detail: string };

export type LibraryImport = {
  id: string;
  kind: "eml" | "image" | "pdf";
  status: "uploaded" | "processing" | "ready" | "failed" | "approved" | "rejected";
  subject: string;
  source_brand: string;
  email_type: string;
  industry: string;
  layout_pattern: string;
  why_it_works: string;
  structure: string[];
  flags: LibraryFlag[];
  animated: boolean;
  compare_verdict: string;
  compare_note: string;
  failure: string;
  source_note: string;
  paired_with: string | null;
  approved_slug: string;
  has_spec: boolean;
  sections: number;
  shot_wide: string | null;
  shot_narrow: string | null;
  shot_ours: string | null;
  size_bytes: number;
  thumb: string | null;
  at: string;
};

export type LibraryImportLog = {
  stage: string;
  model: string;
  system: string;
  prompt: string;
  response: string;
  input_tokens: number;
  output_tokens: number;
  latency_ms: number;
  error: string;
  at: string;
};

export type LibraryOverview = {
  total: number;
  with_spec: number;
  email_type: Record<string, number>;
  industry: Record<string, number>;
  untagged: { email_type: number; industry: number };
};

export const getLibraryQueue = () =>
  request<{ imports: LibraryImport[]; counts: Record<string, number> }>(
    "/admin/library/imports",
  );

export const getLibraryImport = (id: string) =>
  request<LibraryImport & { spec: unknown; logs: LibraryImportLog[] }>(
    `/admin/library/imports/${id}`,
  );

export const getLibraryOverview = () =>
  request<LibraryOverview>("/admin/library/overview");

export const patchLibraryImport = (
  id: string,
  body: Partial<
    Pick<
      LibraryImport,
      "email_type" | "industry" | "layout_pattern" | "why_it_works" | "source_brand"
    >
  >,
) =>
  request<LibraryImport>(`/admin/library/imports/${id}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });

export const approveLibraryImport = (id: string) =>
  request<LibraryImport>(`/admin/library/imports/${id}/approve`, { method: "POST" });

export const rejectLibraryImport = (id: string) =>
  request<LibraryImport>(`/admin/library/imports/${id}/reject`, { method: "POST" });

export const retryLibraryImport = (id: string) =>
  request<LibraryImport>(`/admin/library/imports/${id}/retry`, { method: "POST" });

export const getLibraryLimits = () =>
  request<{ max_bytes: number; max_files: number; accepts: string[] }>(
    "/admin/library/limits",
  );

export type UploadHandle = {
  done: Promise<{ accepted: LibraryImport[]; refused: { why: string; code?: string }[] }>;
  cancel: () => void;
};

/** Upload **one** file, reporting real progress and cancellable.
 *
 *  XHR rather than `fetch`, because `fetch` cannot report upload progress: it
 *  resolves when the response arrives, so a 8MB screenshot is a spinner that
 *  sits still for a minute and then jumps to done. `upload.onprogress` is the
 *  only way to say how far a browser has actually got.
 *
 *  One file per request, because the first production batch went up as a
 *  single 79MB POST: one oversized file would have failed all thirty-five,
 *  and nothing could report which one was at fault.
 *
 *  The API takes only the suffix from the name — an export's filename carries
 *  the account it was exported from, so it is never stored.
 */
export function uploadLibraryFile(file: File, note: string, onProgress: (fraction: number) => void): UploadHandle {
  const request = new XMLHttpRequest();
  const done = new Promise<{
    accepted: LibraryImport[];
    refused: { why: string; code?: string }[];
  }>((resolve, reject) => {
    request.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(event.loaded / event.total);
    };
    request.onload = () => {
      const body = (() => {
        try {
          return JSON.parse(request.responseText) as unknown;
        } catch {
          return null;
        }
      })();
      if (request.status >= 200 && request.status < 300) {
        onProgress(1);
        resolve(
          body as {
            accepted: LibraryImport[];
            refused: { why: string; code?: string }[];
          },
        );
      } else {
        reject(new ApiError(readDetail(body, request.statusText), request.status));
      }
    };
    request.onerror = () => reject(new ApiError("the upload failed", 0));
    request.onabort = () => reject(new ApiError("cancelled", 0));
  });

  const form = new FormData();
  form.append("files", file);
  if (note) form.append("note", note);
  request.open("POST", `${API_BASE}/admin/library/imports`);
  request.withCredentials = true;
  request.send(form);

  return { done, cancel: () => request.abort() };
}

/** Where a photograph of an import is served from. Through the API, never the
 *  bucket: these are pictures of somebody's mail. */
export const libraryShotUrl = (path: string) => `${API_BASE}${path}`;

export async function uploadTemplateImage(slug: string, file: File) {
  const form = new FormData();
  form.append("file", await shrinkForUpload(file));
  const response = await fetch(`${API_BASE}/admin/templates/${slug}/image`, {
    method: "POST",
    body: form,
    credentials: "include",
    cache: "no-store",
  });
  const body = (await response.json().catch(() => null)) as unknown;
  if (!response.ok) {
    throw new ApiError(readDetail(body, response.statusText), response.status);
  }
  return body as { slug: string; image_url: string; bytes: number };
}

/** Ask for a password-reset link. Answers identically whether or not the
 *  address exists, so this endpoint cannot be used to discover who has an
 *  account. */
export const forgotPassword = (email: string) =>
  request<{ sent: boolean; dev_reset_token?: string | null }>(
    "/auth/forgot-password",
    {
      method: "POST",
      body: JSON.stringify({ email, password: "" }),
    },
  );

export const resetPassword = (token: string, password: string) =>
  request<{ reset: boolean }>("/auth/reset-password", {
    method: "POST",
    body: JSON.stringify({ token, password }),
  });

export const resendVerification = (email: string) =>
  request<{ sent: boolean; dev_verification_token?: string | null }>(
    "/auth/resend-verification",
    { method: "POST", body: JSON.stringify({ email, password: "" }) },
  );

/** Re-run the model over an entry's stored design and rewrite its fields. */
export const rereadTemplate = (slug: string) =>
  request<AdminTemplate>(`/admin/templates/${slug}/reread`, { method: "POST" });
