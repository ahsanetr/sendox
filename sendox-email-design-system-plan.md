# Sendox: Brand-aware email design system (implementation plan)

**Goal:** Replace the current "the AI writes one MJML email" approach with a **block-based design system**. The AI picks and fills sections, and our code renders them as professional, brand-specific, MJML-safe emails, similar in quality to Figma-designed emails (reference: `louvera-jul.mjml`).

**Core principle:** The LLM never writes MJML or HTML. It returns a JSON layout spec of sections and props. Code renders that spec using brand tokens and pre-built MJML blocks.

```
Brand kit (DB)  ─┐
Shopify catalog ─┼─► AI composer ──► EmailSpec (JSON, validated) ──► Renderer ──► MJML ──► HTML ──► QA ──► SES
Asset library   ─┘                                                   (blocks + tokens)
```

---

## Reference designs (provided by the team)

We will give you a set of professionally designed reference emails (exported from Figma as images). `reference-designs-overview.png` shows all six side by side. Full-size exports of each will be added to the repo, e.g. `docs/email-references/`. **These set the quality bar.** Every block must be able to reproduce them closely. The set:

1. **Louvera Farsdag:** photo hero with overlaid text and code button, 2-product grid with swatches, image-left product feature, lifestyle image, closing CTA with code box and pill button. (Already rebuilt as `louvera-jul.mjml`.)
2. **Louvera Black Month (EN):** light hero with headline + dark CTA bar, single-product cards stacked vertically with a "-40%" badge, swatches, sale price, "Shop →" text links, closing offer card.
3. **Louvera VIP password:** full-bleed photo hero, a "password" box (large letter-spaced code in a white box), outlined CTA, black section with numbered steps (①②③), white CTA on black.
4. **Louvera early access:** hero with italic headline over a product photo, then a **plain letter-style text block** (greeting, bullet list, sign-off), pill CTA, dark-green footer.
5. **Louvera Mix & Match:** promo top bar, hero with italic offer headline, "bundle" block (product + product with a "+"), dark-green "how it works" band with 3 numbered circles, 3-product grid with "-40%" badges, colour-swatch strip ("Same colour. Same softness."), dark closing banner with pill button, text-link footer.
6. **Bosant Arkivsalg:** serif brand, hero with serif headline + subtitle + dark CTA bar + fine-print disclaimer, then **colour-grouped product sections** (serif colour heading + 2×2 grid of small product cards per colour), icon USP row, dark footer with social icons and contact details.

How to use them:
- Treat each one as a **golden test**. Write its EmailSpec by hand, render it, and compare the screenshots side by side.
- Any visual pattern in them that the 12 v1 blocks can't express becomes a new block (see "v1.1 blocks" in Phase 2).
- Brand differences (Louvera sans/italic vs Bosant serif) must come from the **brand kit alone**, never from forked block code.

---

## Phase 0: Recon (do this first and report back before coding)

Claude Code: inspect the repo and summarise the following before writing anything:
1. Where and how MJML is generated today (files, functions, templates, Celery tasks).
2. The backend framework and how MJML is compiled (Node CLI, HTTP service, `mrml`, etc.).
3. Existing models for Brand/Store, Campaign, Template, and Product, plus multi-tenancy scoping.
4. The AI agent code that produces email content (prompting style, structured output or free text).
5. File/image storage (S3/CDN?) and how Shopify product data is synced.
6. The frontend stack, and whether an email preview/editor screen already exists.

Then propose concrete file paths for the phases below, matching existing conventions. **Do not rewrite working parts. Extend them.**

---

## Phase 1: Brand kit

One record per brand (tenant-scoped). This replaces "a Figma board per brand".

```jsonc
{
  "brand_id": "...",
  "name": "Louvera",
  "logo_url": "...", "logo_width": 120,
  "colors": { "primary": "#1f3a2e", "text": "#111111", "muted": "#555555",
              "bg": "#ffffff", "canvas": "#f1f1ef", "tile": "#f5f3ee",
              "sale": "#b4402a", "button_bg": "#000000", "button_text": "#ffffff" },
  "fonts": { "heading": "Inter", "body": "Inter",
             "fallback": "'Helvetica Neue', Helvetica, Arial, sans-serif",
             "google_fonts_url": "..." },
  "style": { "heading_italic": true, "button_radius": 0, "pill_radius": 30,
             "eyebrow_tracking": "2.5px", "uppercase_buttons": true },
  "voice": { "language": "no", "tone": "calm, premium, short sentences" },
  "usps": ["Fri frakt over 1 200 kr", "60 dagers åpent kjøp", "Klarna"],
  "footer": { "company": "Louvera AS", "links": [ {"label": "Kontakt", "url": "..."} ] },
  "swatch_map": { "Skogsgrønn": "#243830", "Beige": "#cdb9a0" }
}
```
- Validate with a schema (Pydantic/Zod, whichever the stack uses).
- Pre-fill from Shopify where possible (shop name, logo, primary color from theme settings). Everything is editable in a simple settings form.
- `swatch_map` maps the store's color option values to hex codes. It is used by the swatch component.

## Phase 2: Block library (v1: 12 blocks)

Each block = an MJML partial template + a props schema + sensible defaults. Blocks read **only** brand tokens, never hard-coded colors or fonts.

| Block | Props (short) |
|---|---|
| `announcement_bar` | text |
| `logo_header` | (none, from brand kit) |
| `hero_overlay` | image_asset_id, eyebrow, headline, body, cta_label, cta_url, text_color, height |
| `offer_recap` | eyebrow, subline |
| `section_intro` | heading, body |
| `product_grid_2` | products[2] (product_gid, variant_gid?), show_swatches, show_sizes, cta_label |
| `product_grid_3` | products[3], compact layout |
| `product_feature` | product_gid, image_side (left/right), title, meta, cta_label |
| `lifestyle_image` | image_asset_id, link |
| `closing_cta` | heading, body, discount_code?, cta_label, cta_url, button_style (pill/square) |
| `usp_row` | (from brand kit) |
| `footer` | (from brand kit, plus `{{unsubscribe_url}}` and `{{view_in_browser_url}}` merge tags) |

Shared components:
- `button`
- `price` (sale price + struck-through compare_at)
- `swatches` (linked dots per variant color, using `swatch_map`)
- `eyebrow`

**Golden reference:** `louvera-jul.mjml` contains working MJML for every block above. Split it into partials.

**v1.1 blocks (needed to reproduce reference designs 2–6):**

| Block | Seen in |
|---|---|
| `product_card_stack` (single product card, discount badge, text-link CTA) | 2 |
| `code_box` (large letter-spaced code/password, optional label) | 3 |
| `numbered_steps` (3–4 steps; variants: list on dark, or circles in a band) | 3, 5 |
| `letter_text` (greeting, paragraphs, bullet list, sign-off; plain style) | 4 |
| `bundle_pair` (product + product with "+" and a combined CTA) | 5 |
| `swatch_strip` (heading + row of large colour dots) | 5 |
| `dark_banner_cta` (dark background, eyebrow, heading, pill button) | 5 |
| `grouped_product_grid` (group heading + 2×2 small cards; repeat per group, e.g. per colour) | 6 |
| `icon_usp_row` (icons + labels) | 6 |
| `fine_print` (small disclaimer under a CTA) | 6 |

Shared component additions: `discount_badge` ("-40%"), `text_link_cta` ("Shop →"), and social icons in `footer`.

Brand kit additions: `fonts.heading` can be a serif. `style.hero_text_align`. `style.cta_bar` (full-width dark CTA bar vs button).

Rules:
- Image width 2× the display size (retina).
- Every image needs alt text.
- Escape all text props.
- Max 1 hero per email.

## Phase 3: EmailSpec and renderer

```jsonc
{
  "brand_id": "...",
  "subject": "...", "preheader": "...",
  "sections": [
    { "type": "hero_overlay", "props": { ... } },
    { "type": "product_grid_2", "props": { "products": ["gid://shopify/Product/1", "..."] } }
  ]
}
```
- `render(spec) -> {mjml, html, warnings}`.
- Resolve product GIDs into live data (title, price, compare_at, image, variant URLs) at render time, from the synced catalog. **The AI never types prices or URLs.**
- Compile with MJML at `validationLevel: strict`. Fail loudly on errors.
- Store the spec (not just the HTML) on the campaign, so emails stay editable and re-renderable.
- Size guard: warn if HTML > 90 KB (Gmail clips at 102 KB).

## Phase 4: Assets

- **Products:** from the Shopify sync (images, variants, color option, price, compare_at_price).
- **Lifestyle images:** per-brand library. On upload, tag with Claude vision (subject, products shown, mood, season, orientation, safe text area for overlay: top/middle/bottom). Store on S3/CDN.
- The AI selects assets **by ID from a filtered list** it is given (e.g. "season: winter, shows: towel"). This fixes the "cars in a parka email" problem.

## Phase 5: AI composer

- The existing strategy/copywriting agent outputs `EmailSpec` through structured output / tool use.
- Prompt context:
  - the block catalogue (names, purpose, props schema)
  - the brand kit (voice, USPs)
  - the campaign brief
  - candidate products and assets (IDs + short descriptions)
- Composition rules in the prompt:
  - 6–10 sections
  - start with a hero
  - end with closing_cta + usp_row + footer
  - vary section rhythm (grid → feature → lifestyle)
  - one primary CTA message
  - headlines ≤ 8 words
- Validate. On a schema error, send the error back to the model and retry (max 2).

## Phase 6: Visual QA loop

- Use Playwright to screenshot the rendered HTML at 600 px and 375 px.
- Send the screenshots to Claude vision with a checklist:
  - hierarchy
  - text readable over the hero
  - image relevance
  - spacing consistency
  - CTA visible above the fold
  - no broken images
- Score each item and give fixes as **spec patches** (not HTML edits). Apply them once, then re-render.

## Phase 7: Editor UI (form-based, not a canvas)

- Left: a section list (reorder, add from the block catalogue, duplicate, delete).
- Middle: a props form for the selected section (text, product picker, asset picker).
- Right: a live preview iframe (desktop/mobile toggle). Re-render on change, debounced.
- "Regenerate this section with AI" button per section.
- A drag-and-drop canvas (GrapesJS/Easy Email) is **out of scope for v1**.

## Phase 7b: Shared template library (all users)

A **global library of email templates** that every merchant can browse and use as a starting point. The AI composer also uses it as its reference pool.

**How templates get in:**
1. **Seed:** the 6 reference designs (+ `louvera-jul`) are added by the Sendox team as the first library entries.
2. **Merchant-verified emails:** when a merchant **verifies (approves) an email**, a **brand-neutral copy** of it is published to the library automatically. The merchant's own campaign is untouched; the library gets a copy, not the original.

**What "brand-neutral copy" means (stored as an EmailSpec, never HTML):**
- Keep: section types, order, layout props (image side, button style, column count), copy *structure* (e.g. headline length, eyebrow present), campaign type and tags.
- Replace with placeholders: brand kit (rendered with whichever brand kit the viewer has), product GIDs → `{{product_1}}`, asset IDs → asset *descriptions* ("lifestyle, bathroom, warm light"), discount codes → `{{discount_code}}`, prices, URLs, brand names, people's names.
- Copy text: rewrite to a generic example version with the AI, or keep only as "example copy" if the merchant opted in.
- Never include customer data, segment info, merge-tag values or send stats tied to a store.

**Data model:**
```jsonc
LibraryTemplate {
  id, spec (brand-neutral EmailSpec), thumbnail_url (rendered with a neutral demo brand kit),
  campaign_type: "sale" | "launch" | "holiday" | "vip" | "bundle" | "newsletter" | "winback" | ...,
  tags: ["black-friday", "christmas", "product-grid", ...],
  industry: "home-textiles" | "fragrance" | "apparel" | ...,
  source: "seed" | "merchant_verified", source_tenant_id (internal only, never shown),
  verified_at, status: "published" | "hidden",
  stats: { times_used, avg_open_rate?, avg_click_rate? },   // aggregated, anonymised
  embedding (for similarity search)
}
```

**Using the library:**
- **Merchants:** a gallery filtered by campaign type, season, industry and section types. Click "Use this template" → it renders instantly with *their* brand kit and best-matching products → opens in the editor.
- **AI composer:** when generating a campaign, retrieve the top-k similar library templates (vector search on brief + campaign type, ChromaDB) and pass their section lists as few-shot layout examples. Rank by usage/click performance so good layouts are reused more (fits the existing bandit/Thompson-sampling stack).

**Safeguards (must have):**
- **Consent:** merchants opt in (or can opt out) to contributing verified emails, in settings, with a clear explanation. No silent sharing across tenants.
- **Quality gate:** only publish if the email passes the Phase 6 QA checks and strict MJML validation.
- **Dedupe:** skip if a near-identical spec already exists (embedding similarity threshold). Bump that template's stats instead.
- **Moderation:** Sendox admin can hide any library template. A merchant can withdraw their contributions.
- **Tenant isolation:** the library is a separate, global table/collection; no query joins back to the source tenant's data.

**Acceptance:**
- Verifying an email in tenant A publishes a copy that tenant B sees rendered in B's brand, with no A products, names, codes or prices.
- Opting out stops future contributions; withdrawing hides past ones.

## Phase 8 (optional): Hero image renderer

For brands whose look depends on custom fonts that Gmail won't load:
- Render the hero as HTML/CSS through Playwright → PNG → CDN.
- Keep the CTA button as live HTML below or over it, with full alt text.

## Testing and acceptance

- Snapshot tests per block (spec → HTML). Strict MJML validation passes for every block.
- Render the Louvera reference spec and visually compare it with `louvera-jul.mjml` output.
- Hand-write specs for all 6 reference designs. Each must render recognisably close to its reference image (layout, hierarchy, spacing, colours) using only blocks + brand kit.
- Render the same spec with 2 different brand kits. They must look clearly different, with no code changes.
- Manual client checks: Gmail web + app, Apple Mail, Outlook desktop, dark mode.
- Done when: an AI-generated campaign for a seeded test brand passes the QA loop and needs no manual HTML edits.

## Known email constraints (do not fight these)

- Gmail and Outlook ignore web fonts. Always set a fallback stack.
- Outlook: border-radius is ignored (dots become squares, pills become rectangles). Background images rely on `mj-hero` VML.
- No JS, no CSS grid/flex. MJML columns only.
- Keep live text for prices, CTAs and the body. Image-only emails hurt deliverability.

## Suggested order

Phase 0 → 1 → 2 (v1 blocks) → 3 (a demo is possible here using hand-written specs) → v1.1 blocks until all 6 reference designs render → 4 → 5 → 6 → 7 → 7b (seed library first, then merchant-verified publishing) → 8.
