# Brand context library and creative pipeline — where we actually are

Read-only audit, 7 December 2026, against `b0389a9`. No code was changed, no
crawl re-run. Anything I could not verify is marked **unverified** rather than
guessed.

The target this is measured against: Sendox keeps a **brand context library**
per brand (catalogue, images, kit, voice, sourced facts, locale, email
library), filled from crawl + Shopify + merchant edits. On every request a
**context resolver** passes only the relevant slice into a creative pipeline
(design and copy together, ≥2 references, visual QA, fact check) that produces
Figma-quality email. Everything derived from the brand's own data; fixed rules
only for factual truth and email-client constraints.

---

## 1. What the documents and the code say

### 1.1 The SRS — and two places it contradicts the dynamic principle

`Sendox_SRS_Final.docx` (147k chars) defines 25 modules. The ones that matter
here are M6 (brand onboarding and context extraction), M7 (vectorisation),
M8 (RAG retrieval and prompt assembly), M9 (Strategy Agent), M10 (Copywriting
Agent), M11 (Design Agent and MJML renderer), M12 (validation and approval)
and M19 (optimisation and closed-loop learning).

Most of it supports the target directly. M6 asks for multi-source brand
extraction with merchant intake and overrides; M7 FE-7 asks for a manual
override interface; M8 asks for top-K retrieval with a configurable threshold
and re-ranking, a modular prompt-fragment library, and token budgeting. That
is a brand context library and a resolver in all but name.

**Two requirements are written the opposite way to the principle, and the
code followed the document rather than the principle:**

- **M11 FE-1/FE-2** specify "a library of 12–15 pre-built responsive MJML
  layouts" and "AI-driven layout *selection* based on email purpose". That is
  template picking. The composer direction — the model designs the email from
  blocks, inspired by several references — is a deliberate departure, and the
  three fixed layouts still in the tree are the SRS version.
- **M10 FE-3** specifies "structured email content: hook, value proposition,
  social proof and CTA". That is the fixed copy schema, named in the
  requirement. `copywriter.py` implements it literally.

So the hardcoded copy schema is not an oversight — it is traceable to the
SRS. Changing it is a scope decision, not just a refactor, and worth recording
as such.

M9 (Strategy Agent) and M19 (learning loop) are both `todo`. The pipeline
therefore has no planner in front of it and no feedback behind it: the brief
goes straight from the merchant's sentence into copy and design.

### 1.2 Amaima's `e27ef98` — Guidelines screen

The brand guidelines UI: `apps/web/src/components/guidelines/`. The merchant
can see and edit what Sendox read off the site. This is the write path for
merchant edits, which the library needs and which nothing else provided.

### 1.3 Amaima's `658d54a` — the substantial one

55 files, +8,387 lines. Five new modules, each of which closes a gap I had
written up as an open problem two days earlier. Summarised in my own words:

- **`clients/crawl_plan.py` (595 lines) — guided crawl.** The crawler used to
  take the first 120 sitemap URLs; Shopify lists products first, so a shop
  with 120 products spent its whole budget on product pages and never opened
  About, the FAQ or shipping. Now every candidate URL is given a **role**
  (`home`, `about`, `faq`, `shipping`, `returns`, `size_guide`,
  `sustainability`, `reviews`, `collection`, `product`, `blog`, `legal`), each
  role has a budget, and provenance breaks ties — a page the brand links from
  its own home page outranks one that merely exists in the sitemap. Pure
  function: candidates in, plan out, no network, so it is testable.
- **`services/site_colors.py` (650 lines) — colour *roles* with evidence.**
  The previous version collected every colour in the stylesheet and guessed
  (darkest = brand, most saturated = sale). Two faults: the bag was polluted
  by installed apps — the same two greys came back as "brand colours" for
  three unrelated shops because all three use one reviews widget — and the
  guess ignored what the theme actually states. It now reads roles from two
  kinds of evidence that hold on any theme: what a variable is *called*, and
  what a rule is *applied to* (the background on `.btn`). It keeps the proof.
- **`services/site_fonts.py` (241 lines) — typefaces, and what an inbox can
  do with them.** Every kit used to start in Inter with italic headings
  because fonts were never read. Two separate steps: *reading* (CSS custom
  properties first, then `body`/`h1` rules) and *choosing* — a brand's own
  face (`HearsBody`) cannot load in an email, so the answer is the first
  family in the brand's own stack that an email can use. That makes the
  fallback the brand's decision rather than ours.
- **`services/product_lookup.py` (372 lines) — the products a brief is about.**
  Two separate fixes. *Looking up:* the brief is searched on the shop itself
  through the public search endpoint, and a product URL in the brief is
  fetched directly, so a product outside the first 60 can still be written
  about. *Choosing:* `most_relevant()` scores lexical overlap weighted by
  field — title ×3, product type ×2, tags ×1 — and replaces the alphabetical
  cut.
- **`services/claim_check.py` — two-layer fact check.** A regex pass over
  claims whose *shape* gives them away (money, percent off, stock, deadlines)
  that always runs, plus a model pass for claims with no shape. Explicitly
  not a fallback: the regex layer catches the category that costs a merchant
  money, without a network call, so it cannot be unavailable when it matters.
- Plus `clients/site_regions.py` (514 lines), `brand_profile` corrections (the
  merchant's version of what Sendox observed), `derive.py` +208 lines, and
  ~1,300 lines of tests. Suite went 759 → 916 passing.

**Correction to my earlier audit.** On 5 December I reported that products
reached the prompt alphabetically, and showed that Bosant's first twelve were
five pyjamas and seven sleep masks while fifteen `Formsydd laken` never
appeared. **That is fixed.** `copywriter.py:126` now calls
`product_lookup.most_relevant(...)` and line 206 calls
`ensure_for_brief(...)`. My finding was correct when written and is now stale.

### 1.4 The current design pipeline

- **`design/composer.py`** — the brief → analysis → design plan → `EmailSpec`
  loop. `MAX_ATTEMPTS = 3` in one flattened retry loop. Block vocabulary is
  generated from the pydantic models rather than written out, so the prompt
  cannot drift from what the renderer accepts.
- **`design/inspiration.py`** — library retrieval re-ranked for *diversity*:
  Maximal Marginal Relevance, `LAMBDA = 0.6`, `DEFAULT_K = 6`, a hard
  near-duplicate guard at `0.8`, thumbnails cropped to `MAX_ASPECT = 2.5`.
  Each reference goes to the model as spec + description + image.
- **`design/plan.py`** — the plan schema and the anti-copy check:
  `TOO_SIMILAR = 0.75` normalised edit distance over block-type sequences,
  `MIN_REFERENCES = 2`.
- **`design/blocks.py` / `design/renderer.py`** — the block vocabulary and
  MJML emission; `compare_at` exists here as a *render-time* field only.
- **`services/copywriter.py`** — writes the words. Still the fixed four-part
  body.
- **`services/designer.py`** — orchestrates. `render_composed` is the
  composer path (`layout_id = "composed"`); `fallback_layout` is the
  fixed-layout path, and its own comment says it "is not error handling; it is
  the default behaviour".

### 1.5 The progress page

`docs/progress-detail.json`, `updated: 2026-12-02` — **stale by five days and
does not reflect `658d54a` at all**. It reports M6/M7/M8/M10/M12 `done`,
M11 `partial`, M9/M19 `todo`; design track CP1–CP2.1 `done`, CP3/CP3.1
`building`, CP4 `todo`. The guided crawl, site colours, site fonts, product
lookup and brand corrections are all absent from it.

---

## 2. Current code mapped onto the target

### 2.1 Brand context library — the stores

| Store | State | Where it lives | Gap |
|---|---|---|---|
| **Catalogue** | **partial** | `models/contact.py` (Product), `services/public_brand.py` (public `/products.json`, `PRODUCT_LIMIT = 60`), `services/shopify_sync.py` (Admin API, full), `services/product_lookup.py` (on-demand lookup) | no `compare_at_price` anywhere in ingestion; no collection membership; no inventory; no variants past the first. `product_type` set on 25 of 60 Bosant rows |
| **Images** | **partial** | `models/brand_asset.py`, `services/assets.py` (measure, dHash, luminance by third → `safe_text_area`, darkening), `services/product_images.py`, `services/asset_store.py` (S3, tenant-prefixed) | pool is unranked: `assets.usable()` returns *every* non-rejected asset ordered by source then width. No relevance to the brief |
| **Brand kit** | **done** | `design/derive.py` (computed live, WCAG contrast picks), `design/kit.py`, `models/brand_kit.py` (overrides only), `services/site_colors.py`, `services/site_fonts.py` | kit is derived per request and not cached; fine for now |
| **Voice** | **partial** | `services/brand_analysis.py` (one Sonnet call → `brand_analyses`, versioned, restorable), `services/brand_context.py` (merchant overrides layered over analysis), guidelines UI | no voice *scorer*. M12 FE-2 (semantic similarity against the knowledge base) not built |
| **Sourced facts** | **partial** | `services/claim_check.py`, `services/findings.py`, `models/validation.py` | regex layer is English and `£$€`/GBP/USD/EUR only — see §3 |
| **Locale** | **missing** | `tenants.timezone` only | no language field, no currency field. Everything infers from text |
| **Email library** | **done (as fixtures)** | `design/references.py` (6 specs), `design/reference_kits.py`, `models/email_template.py` (26 rows), `services/templates.py` | the library is Norwegian-brand-heavy (Louvera, Bosant), so the moodboard carries their aesthetic. Data bias, not logic |

### 2.2 Creative pipeline — the steps

| Step | State | Where | Gap |
|---|---|---|---|
| **Context resolver** | **partial, and split** | `services/brand_context.compose`, `services/prompt_assembly.py`, `services/retrieval.py` (`DEFAULT_TOP_K = 12`, threshold `0.32`, `MAX_PER_SOURCE = 2`), `copywriter.product_block`, `designer` assembling its own | **there is no single resolver.** Copy and design each assemble their own context, by different rules, from different stores. No token budget (M8 FE-6). No cross-encoder re-rank (M8 FE-3) |
| **Creative director** (design + copy together) | **missing** | — | copy runs first (`copywriter.write`), design second (`designer.render`) over the finished copy. They never negotiate, so the design cannot ask for shorter copy and the copy cannot be written to a shape |
| **≥2 references** | **done** | `design/plan.py:33` `MIN_REFERENCES = 2`, enforced; `inspiration.py` MMR for diversity | the one build I inspected (`5c691b30…`) has `single_reference_reason` in its plan — **unverified** whether it actually borrowed from one |
| **Render** | **done** | `design/renderer.py`, `services/mjml` sidecar, `design/blocks.py` | |
| **Visual QA loop** | **missing** | — | CP4. Playwright is deliberately out of the image |
| **Fact check** | **partial** | `services/claim_check.py`, `services/validation` + approval queue | locale-blind (§3). Not wired *into* the generation loop — it validates after, it does not cause a rewrite |
| **Learning loop** | **missing** | — | M19 `todo`. `email_renders` and `prompt_logs` hold the raw material; nothing reads them back |
| **Strategy/planner** | **missing** | — | M9 `todo`. The brief is the merchant's sentence, parsed by `composer.analyse` |

---

## 3. What is hardcoded, and where

Ordered by how much it breaks the principle.

### 3.1 Fixed copy schema — the clearest violation

| File:line | What |
|---|---|
| `services/copywriter.py:305` | `for part in ("hook", "value", "proof", "close")` — the body is four named slots |
| `services/copywriter.py:356` | `if not parsed["body"].get("hook")` → warning "the email opens with nothing" |
| `services/prompts.py:142–147` | the four parts defined in the prompt |

Every email, for every brand and every brief, is written into the same four
boxes. A newsletter and a flash sale are not the same shape. Traceable to
SRS M10 FE-3 (§1.1).

### 3.2 Fixed layouts

| File:line | What |
|---|---|
| `services/email_layouts.py:427, 440, 453` | `announcement`, `single-product`, `product-showcase` |
| `services/designer.py:290` | `fallback_layout(...)` — chooses between them by product count |
| `services/designer.py:19` | comment: "`fallback_layout` is not error handling; it is the default behaviour" |

Still reachable. SRS M11 FE-1/FE-2 asks for exactly this (§1.1).

### 3.3 Locale: English-only heuristics, no locale store

| File:line | What | Effect on a Norwegian brand |
|---|---|---|
| `services/claim_check.py:72` | `MONEY` = `[£$€]` or `GBP\|USD\|EUR` | **"499 kr" is not seen as a money claim** |
| `services/claim_check.py:73` | `PERCENT_OFF` = `off\|discount\|reduction` | "40 % rabatt" not matched |
| `services/claim_check.py:75,79,86` | `STOCK`, `DEADLINE`, `FREE_SHIPPING` — English words | "gratis frakt" not matched |
| `services/product_lookup.py:54` | `_INSTRUCTION` — English stopwords | Norwegian function words ("og", "for", "på") count as content and dilute the relevance score |
| `services/product_lookup.py:140` | `_SALE` = `sale\|discount\|deal\|offer\|…` | "salg", "tilbud" not detected |
| `services/site_fonts.py:40–41` | `SANS_FALLBACK` Helvetica / `SERIF_FALLBACK` Georgia | defensible — these are email-client constraints, not brand logic |

There is **no locale store at all**: no language, no currency on the tenant.
Bosant is a Norwegian brand selling in NOK, and the fact checker — the one
component whose job is factual truth — is blind to its currency. This is the
most consequential item in this document.

### 3.4 Magic limits

Each is reasonable on its own; none is derived from the brand or the brief.

| File:line | Constant |
|---|---|
| `services/copywriter.py:64,66,67,68` | `MAX_PRODUCTS = 12`, `SUBJECT_MAX_CHARS = 60`, `PREHEADER_MAX_CHARS = 100`, `MIN_SUBJECTS = 3` |
| `services/public_brand.py:44` | `PRODUCT_LIMIT = 60` |
| `clients/storefront.py:38,141` | `MAX_PAGES = 60`, `MAX_IMAGES_PER_PAGE = 12` |
| `services/retrieval.py:40,44,48` | `DEFAULT_THRESHOLD = 0.32`, `DEFAULT_TOP_K = 12`, `MAX_PER_SOURCE = 2` |
| `design/inspiration.py:40,49,51,255` | `LAMBDA = 0.6`, `NEAR_DUPLICATE = 0.8`, `DEFAULT_K = 6`, `MAX_ASPECT = 2.5` |
| `design/plan.py:29,33` | `TOO_SIMILAR = 0.75`, `MIN_REFERENCES = 2` |
| `design/composer.py:71` | `MAX_ATTEMPTS = 3` |
| `services/brand_analysis.py:42,43,44` | `MAX_PRODUCTS = 60`, `MAX_PAGES = 25`, `MAX_PAGE_CHARS = 2_000` |

`MAX_PRODUCTS = 12` is the one that bites: a 60-product catalogue with five
colourways per product spends twelve slots on two or three real products.

### 3.5 Brand-specific logic — none found

Searched the whole API source for `bosant|louvera|hears|colourpop|magicspoon|
gymshark|brooklinen`. Matches appear **only** in `design/references.py` and
`design/reference_kits.py` — the reference library itself, which is what it is
for. `REFERENCE_KITS = {"louvera": …, "bosant": …}` renders those reference
specs with their own kits. **No brand-conditional business logic anywhere.**

---

## 4. Live on Railway

| | |
|---|---|
| Commit | `b0389a9dad22` |
| Migration | `c8d3f1a6e2b9` (head) — includes both of `658d54a`'s: *guided crawl: a page's role…* and *brand corrections…* |
| Services | api, worker, beat, mjml, chroma, Postgres, Redis — all Online |
| `/health/ready` | ok: postgres, redis, chromadb, mjml |
| RLS | `enforced: true`, `enforced_by_connection: true`, `connection_role: sendox_app`, no unprotected tables |
| Tables | 27 |
| Region | compute and all three volumes in `iad` (US East) |

### `brand_eval` — cannot be run here

`apps/api/scripts/brand_eval.py` + `tests/fixtures/brand_expectations.json`
hold human-written expectations for **seven shops**: hears.com, colourpop.com,
magicspoon.com, bosant.no, louvera.no, brooklinen.com, gymshark.com.

`run` reports `no snapshots — run snapshot <url> first`. Snapshots live in
`var/brand-eval/`, outside git, so they exist only on the machine that made
them. Producing a result needs `snapshot` against seven live shops, which is
a crawl — out of scope for this read-only pass. **So there is no brand_eval
result to report.**

Two notes: the script's docstring references `tests/test_brand_eval.py`, which
**does not exist** — so nothing in CI exercises it. And `brand_eval` scores
*brand detection*, not email quality; it is not the evaluation set §5 needs,
though it is the right shape to copy.

---

## 5. Proposed build plan

Ordered so each step is verifiable on its own, and built **on** Amaima's
modules rather than beside them. Effort is my estimate of focused work.

| # | Step | Builds on | Effort |
|---|---|---|---|
| 1 | **Locale store.** `language` + `currency` on the tenant, detected at crawl (`html lang`, prices on product rows, Shopify's own locale) and merchant-editable in the Guidelines screen. | `site_regions.py`, guidelines UI | 0.5 day |
| 2 | **Make `claim_check` locale-aware.** Currency symbols and claim vocabulary from the locale store, not literals. Keep the regex layer's always-on property. | `claim_check.py` | 0.5 day |
| 3 | **One context resolver.** A single module that, given a brief, returns the slice: catalogue (via `most_relevant`), images, kit, voice, facts, locale, references — with a token budget (M8 FE-6). Copy and design both consume it, replacing their two private assemblies. | `product_lookup`, `brand_context`, `retrieval`, `prompt_assembly` | 2 days |
| 4 | **Rank the image pool.** `assets.usable()` → relevance-ranked by the same scoring `product_lookup` uses, plus `safe_text_area` fitness for the block that will hold it. | `assets.py`, `product_lookup.score` | 1 day |
| 5 | **Drop the fixed copy schema.** The design plan states what each section needs; copy is written to *those* slots. Requires §3.1 and an SRS deviation note. | `composer`, `copywriter`, `plan` | 2 days |
| 6 | **Creative director: one pass.** Design plan and copy produced together so the shape and the words constrain each other. Removes the copy-then-design ordering. | `composer`, `copywriter` | 2–3 days |
| 7 | **Fact check inside the loop.** A failed claim causes a rewrite rather than a warning after the fact. | `claim_check`, `composer` retry loop | 1 day |
| 8 | **Visual QA loop (CP4).** Render → screenshot → model critique → one bounded revision. Playwright enters the image here. | `renderer`, `mjml` | 2–3 days |
| 9 | **Retire the fixed layouts** once the composer's failure rate is measured, replacing `fallback_layout` with a retry or an honest error. | `designer`, `email_layouts` | 0.5 day |
| 10 | **Learning loop (M19).** Verified emails back into the library; `prompt_logs` and `email_renders` read back. | `references`, `templates` | 3 days+ |

Steps 1–4 are the brand context library. 5–7 are the creative pipeline.
8–10 are quality and feedback. Nothing before step 5 requires an SRS
deviation; step 5 does, and step 9 does.

### Evaluation set

The thing that proves it works for **any** brand, not for Bosant.

**Brands — the seven `brand_expectations.json` already names**, which span
the variation that matters: `bosant.no` and `louvera.no` (Norwegian, NOK,
small catalogue), `hears.com` (own webfont, single product line),
`colourpop.com` (thousands of SKUs — the case that broke product lookup),
`magicspoon.com` (fonts buried seven stylesheets deep),
`brooklinen.com` and `gymshark.com` (large US/UK brands, English, USD/GBP).

**Brief types — four per brand**, 28 runs: **sale** (needs a sourced
discount and a `compare_at`), **launch** (one product, no discount),
**gift** (seasonal, multiple products, no discount), **newsletter** (no
product push at all — the case the four-part copy schema fits worst).

**One rubric**, scored 0–2 per criterion so a run can be compared across
brands:

| Criterion | 0 | 1 | 2 |
|---|---|---|---|
| Factual truth | an unsourced price, discount or claim | all claims sourced, some vague | every claim traces to a row or page |
| On-brief | wrong products or wrong intent | right intent, weak product choice | products and intent both right |
| Brand fit | generic; could be any shop | palette and voice roughly right | indistinguishable from the brand's own |
| Design quality | broken or template-looking | clean but unremarkable | would pass as designed |
| Reference diversity | borrowed from <2 | 2 references, similar | ≥2, visibly different |
| Locale | wrong language or currency | right language, currency formatting off | both correct |
| Client safety | renders broken in Outlook or at 375px | minor issues | clean everywhere |

Pass bar: **no zeros on Factual truth or Client safety** for any of the 28,
and a mean ≥ 1.5 overall. Report per brand *and* per brief type, because the
failure we care about is "works for Bosant, fails for ColourPop".

Scoring needs a human for Brand fit and Design quality; the rest can be
automated from the render and the claim-check output.

---

## Open questions

- Whether `5c691b30…`'s plan borrowed from one reference or two. The field
  `single_reference_reason` is present; I did not parse
  `sections[].borrowed_from`. **Unverified.**
- Whether the connected-workspace sync fetches checkouts as well as orders.
  The scope is requested and the report counts customers/orders/products.
  **Unverified.**
- Why `/collections.json` is still unused. No rationale anywhere in the code,
  and collections are the obvious relevance signal for step 3.
