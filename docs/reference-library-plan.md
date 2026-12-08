# Growing the reference library

**Date:** 8 December 2026 · **Status:** §2 done (migration `a1c4e7b90d31`, the fourteen tagged by hand via `scripts/backfill_reference_tags.py`); §3 the import flow is next; §8 is the collecting brief

The design agent is only as broad as the emails it has seen. This is what the
library holds today, what it is missing, and how emails get into it — by
import, and by a merchant approving one we made.

---

## 1. What is in there today

`email_templates` holds **26 rows: 14 references and 12 archetypes.** The two
are not the same thing and should not be counted together — an archetype is a
description of a campaign type, a reference is a real email. The SRS change
note's "26 rows today, so the 12–15 count is met and exceeded" counts both;
the honest number against FE-1 is **14**. Six of those 14 also have real
`EmailSpec`s in `design/references.py`; the rest are a screenshot plus a prose
description of their structure.

### By industry — there is one

| Industry | References |
|---|---|
| Home textiles / interiors (Bosant 7, Louvera 6) | 13 |
| Home fragrance (Flomel 1) | 1 |
| Everything else | **0** |

Three brands, all Nordic, all home goods. There is no beauty email, no
apparel email, no food or supplement email, nothing from electronics, pets or
fitness. ColourPop is in the current evaluation as a beauty brand with **no
reference from its own industry**, which is the generalisation risk stated as
plainly as it can be.

### By email type — it is a sale library

| Type | References |
|---|---|
| Sale / discount | **8** |
| Early access / VIP | 2 |
| Gift occasion | 1 |
| Mechanic explainer (mix & match) | 1 |
| Browse reminder | 1 |
| Colour story | 1 |
| **Launch** | **0** |
| **Newsletter** | **0** |
| Welcome, post-purchase, back-in-stock, cart abandonment, review request, transactional | **0** |

The evaluation asks for four brief types — sale, launch, newsletter,
collection. For two of them the agent is blending *sale* emails, because that
is all there is. That is a prediction, not a complaint: launch and newsletter
should score lower than sale, and if they do, this table is why.

### The schema cannot describe any of this

`email_templates` has `slug, name, goal, when_to_use, pitfall, layout_id,
subject_examples, structure, position, kind, image_url, notes`.

There is **no industry column, no email-type column, no layout-pattern column
and no "why it works" column.** Every number in the two tables above was
derived by reading slugs and goals. Nothing can be selected, counted or
audited by industry or type until those fields exist, and the import flow
below has nowhere to put its tags. This is step one and everything else waits
on it.

---

## 2. Step one: the fields

A migration adding to `email_templates`:

| Column | Why |
|---|---|
| `industry` | enum-ish text, the gap in §1. Selection can then balance a moodboard across industries instead of handing a beauty brand six bedding emails. |
| `email_type` | sale, launch, newsletter, welcome, post-purchase, back-in-stock, cart, browse, gift, VIP, transactional. **For diversity and coverage only** — see §9. An earlier draft of this line said it "lets `inspiration.gather` prefer the brief's own type", which is exactly the thing not to build. |
| `layout_pattern` | hero-led, grid-led, letter, single-product, editorial, code-box. Coarser than `layout_id` and about shape rather than implementation. |
| `why_it_works` | one paragraph. The agent is shown this; it is the difference between "here is a picture" and "here is what to take from it". |
| `provenance` | `curated` (we added it), `merchant` (someone approved ours), `imported` (uploaded). §5 depends on this existing. |
| `source_brand` | which brand's email it is, so a brand's own emails can be excluded from its own moodboard. |
| `consent` | whether this may be shown to other workspaces. §5 cannot ship without it. |

Backfilling the 14 existing rows is an afternoon of reading them, and it is
worth doing by hand rather than by model: 14 rows are the ground truth every
later tag is judged against.

---

## 3. The import flow

Upload a screenshot (or HTML) → get a reference. Four stages, and the third
is the one that makes it real rather than a filing cabinet.

**1. Take the artefact.** A PNG/JPEG/WebP screenshot, or an HTML file. The
screenshot is the thing the agent is actually shown, so it is required; HTML
is optional and only improves stage 2.

**2. Derive a draft.** One model call, vision, returning:

- an `EmailSpec` in *our* block vocabulary — not a transcription of the
  original's markup, because the point is to describe the email in terms the
  composer can borrow from;
- a description of its structure, band by band;
- the four tags from §2 (`industry`, `email_type`, `layout_pattern`,
  `why_it_works`).

Where HTML was supplied, the block sequence can be checked against it rather
than guessed from pixels.

**3. Prove the draft compiles.** The derived spec is rendered through the real
renderer with a stand-in brand kit. If it does not compile, or the render
looks nothing like the screenshot, the draft is wrong and the import stops.
This is the stage that stops the library filling up with specs that describe
emails nobody can build — a reference the composer cannot borrow from is
worse than no reference, because it is still shown and still spends attention.

**4. A person approves it.** They see the screenshot, the derived spec's
render beside it, and the tags, and they fix or reject. Nothing enters the
library unapproved. The model drafts; a person is accountable.

---

## 4. The anti-copy check stays on, and gets harder

`design/plan.py` refuses a plan whose block sequence is within 0.75
normalised similarity of any single reference, and requires
`MIN_REFERENCES = 2`. Both stay. Two things change as the library grows:

- **The nearest reference gets nearer.** With 14 references a novel plan is
  easy; with 300, some reference will resemble almost any sensible plan, and
  a fixed 0.75 ceiling will start refusing good designs. The threshold has to
  be re-measured against library size — the quantity to watch is the
  *distribution* of nearest-reference similarity across the evaluation runs,
  not one threshold chosen once. Today's runs sit around 0.46–0.75; that
  distribution is the baseline to keep measuring.
- **Similarity is only block sequence.** It cannot see that two emails use the
  same photograph treatment or the same voice. As the library grows this gets
  less adequate, and the pairwise critic (§6) is the cheap way to notice
  before a metric does.

---

## 5. Merchant-approved emails, added automatically

The loop the project wants: an email a merchant approved becomes a reference
for everyone. Three things have to be true first.

**Consent, in writing.** A merchant's email is their design and their offer.
Showing it to another workspace is a licence question, not a feature flag, and
it belongs in the terms before one row is written. `consent` in §2 is the
field; the terms are the work. Default must be off.

**A gate that is more than "approved".** Approval means the merchant was
happy to send it, not that it is exemplary. The gate should be: validation
clean (no blockers), the review passed with no zeros, the measured subtotal
(spacing + hero + images) at 6/6 — the statistic calibration showed to be
reliable — and, where the send happened, no evidence it did badly. Everything
else is a candidate for human review, not an automatic reference.

**Protection against the loop eating itself.** If our own output becomes our
own inspiration, the agent converges on its own habits and the library stops
being a window onto how real brands design. Mitigations, all cheap:

- `provenance` is recorded, and `merchant` references never make up more than
  a set fraction of a moodboard;
- a brand's own emails are excluded from its own moodboard via `source_brand`
  — otherwise the agent is shown its last email for that brand and the
  anti-copy check becomes the only thing standing between it and repetition;
- the curated, real-brand references keep a floor in every moodboard.

**Louvera is the live example of why `source_brand` matters.** Six of the 14
references are Louvera's own sent emails, so an email designed for Louvera is
being inspired by Louvera — which makes it the easiest brand in the
evaluation and its scores the least transferable. That is a measurement
problem today and would be a product problem at scale.

---

## 6. What to add next, in order

Priority is where the gap costs the most, which is where the evaluation asks
for something the library has never seen:

1. **Launch emails** — 0 today, and a brief type in the evaluation. 4–6, across industries.
2. **Newsletters** — 0 today, the brief type the old copy schema fitted worst. 4–6.
3. **Beauty and apparel** — 0 today, and ColourPop and Gymshark are in the brand set. 6–8 across both.
4. **Post-purchase and back-in-stock** — 0 today, and both are the obvious next campaigns once sending works.
5. **Food/supplements** — 0 today; Magic Spoon is in the brand set.

A library of ~40 references covering 5 industries and 8 email types is a
different instrument from 14 covering one industry and six types, and it is
perhaps two days of import work once §2 and §3 exist.

---

## 7. How we will know it worked

The evaluation already reports per brief type and per brand, so the
prediction is testable and specific:

- **Launch and newsletter runs score below sale runs today.** Adding launch
  and newsletter references should close that gap. If it does not, the gap
  was never about the library and we learned something more valuable.
- **The pairwise critic** (better/equal/worse against the most structurally
  similar library email) is the measure that cannot drift with the rubric's
  wording. Its distribution before and after an import is the clearest
  evidence that a bigger library produces better emails.
- **Nearest-reference similarity** stays below the anti-copy ceiling as the
  library grows. If it creeps up, the agent is converging, and §4 is where to
  look.

---

## 8. The target mix: ~40 references

Written after the migration landed and the fourteen were tagged by hand, so
the "have" column is a query rather than an estimate:

```sql
select industry, email_type, count(*) from email_templates
where kind = 'reference' group by 1, 2;
```

Two rules decide the shape, and both come from how selection actually works.
`inspiration.gather` picks six and the composer must borrow from at least two
of them, so **any type with fewer than three references cannot be blended
within its own type** — it will always be padded with sale emails, which is
exactly what happens today. And no industry should dominate, because a
moodboard of six is drawn from the whole library: at 93% home textiles, a
beauty brand gets bedding.

### Have (14)

| Industry | Count | Types |
|---|---|---|
| home-textiles | 13 | sale 7, early-access 2, browse-reminder 1, bundle-offer 1, gift-occasion 1, product-story 1 |
| home-fragrance | 1 | sale 1 |

### Target (40) — 26 to collect

| Industry | Sale | Launch | Newsletter | Collection / edit | One more | To collect |
|---|---|---|---|---|---|---|
| Home & interiors *(have 14)* | — | 1 | 1 | — | — | **2** |
| Beauty & cosmetics | 1 | 1 | 1 | 1 | gift, back-in-stock | **6** |
| Apparel & activewear | 1 | 1 | 1 | 1 | gift, post-purchase | **6** |
| Food & supplements | 1 | 1 | 1 | 1 | welcome | **5** |
| Outdoor & technical | 1 | 1 | 1 | 1 | — | **4** |
| Accessories / jewellery | — | 1 | 1 | — | gift | **3** |

Which lands the library at:

- **By type:** sale 12, launch 6, newsletter 6, collection 4, gift 3,
  early-access 2, post-purchase 2, welcome 1, back-in-stock 1,
  browse-reminder 1, product-story 1, bundle-offer 1.
- **By industry:** home 16 (40%), beauty 6, apparel 6, food 5, outdoor 4,
  accessories 3.

Sale drops from 57% of the library to 30% without removing anything, launch
and newsletter go from nothing to six each — enough to blend within type —
and every brand in the evaluation set gains an industry match: ColourPop
beauty, Gymshark apparel, Magic Spoon food, Northpeak outdoor, Brooklinen and
Bosant and Louvera home.

Home at 40% is still the largest share and should fall, not by deleting
anything, but because the next forty are easier to spread once the first
non-home industries exist.

### What makes a collected email usable

Per email, so the import flow has what it needs and a person is not re-asked:

- **A full-length screenshot**, the whole email top to bottom, rendered at
  **600px wide** — the width every reference is compared at, and the width
  the composer designs for. A phone screenshot of the top third is not a
  reference.
- **The brand's name** and roughly **when it arrived**, for `source_brand`
  and for judging whether a design is current.
- **The HTML, where it can be saved** (most clients will "show original").
  Optional, and it makes the derived spec markedly better: the block
  sequence can be checked against the markup instead of inferred from pixels.
- **A one-line note on why you kept it**, if anything stands out. The flow
  generates `why_it_works`, but the person who chose the email usually knows
  something the picture does not show.

Two or three emails per industry/type cell is enough; a fourth of the same
shape adds less than one in an empty cell.

### The consent question, before any of this is shown to a merchant

All fourteen existing references are `consent = false` and the backfill left
them that way deliberately. They are other brands' marketing emails kept as
design research, and that is not obviously the same footing as a merchant
letting us show *their* email to other merchants. Two separate decisions:

1. **For curated references** (what you are about to collect): is design
   research our position, and does it hold if a reference's screenshot is
   visible in the product rather than only inside the model's prompt? Today
   the screenshots are served from the web app's public directory, so they
   are already visible to anyone who looks.
2. **For merchant-approved emails** (§5): consent has to be explicit, opt-in,
   and in the terms before the first row is written.

Nothing reads `consent` as a filter yet. It must not start until (1) is
answered, because every row is currently false and selection would go dark.


---

## 9. Taste, not templates

Decided 8 December 2026, and it governs everything above. The tags exist so
that a moodboard can be **varied** and so that gaps can be **counted**. They
are not instructions, and they are never shown to the design agent as a menu
to pick from.

The distinction matters because the failure it prevents is the one this whole
project is arguing against. A tagged library plus "here is a sale email,
design a sale email" is a template system with extra steps: the agent learns
that a sale email has a hero, a grid and a code box, and every sale email it
designs has a hero, a grid and a code box. A varied moodboard plus "here is
what good design does" is a different instrument — the agent sees a letter, a
grid, an editorial band and a code box together, and has to decide what this
brand and this brief need.

**What this means concretely:**

- **Moodboards mix types, industries and styles.** `inspiration.gather`
  keeps selecting for difference by Maximal Marginal Relevance; it must not
  filter to the brief's `email_type`. A newsletter brief may well be served
  best by seeing a letter, a sale and a gift email — and with eight of
  fourteen references being sale emails today, strict filtering would hand a
  newsletter brief nothing at all.
- **Tags steer diversity, not selection.** Their legitimate use inside
  selection is making sure six references are not six sale emails from one
  industry. That is the opposite of filtering by type.
- **`why_it_works` is written as a principle, not a recipe.** "A long sale
  email stays readable when each product gets its own full-width row, because
  the reader learns where to look once" — not "use stacked cards for sales".
  The fourteen backfilled entries are written this way; the import flow's
  derivation prompt has to be held to it, and that is the thing most likely
  to drift, because a model asked to describe an email will happily produce
  instructions.
- **Screenshots lead; specs stay in the background.** The agent is shown the
  pictures first. The `EmailSpec` exists so that what it borrows is
  buildable, not so that it has a structure to copy. It stays available to
  the composer and out of the way.
- **At ~40 references, write a taste guide.** One short document of the
  principles the library has in common — what these emails do that a
  template-filler does not — generated from the collection and read by the
  creative step. It replaces nothing: the moodboard still carries the
  pictures. It gives the agent the general case alongside the specific ones.
  Not before ~40: a taste guide drawn from fourteen home-textile emails would
  be a description of Nordic bedding marketing.

### Which model does which job

The creative step is the product and gets the best model available
(`anthropic_model`, today `claude-opus-5-5`). Tagging, checks, comparisons
and chores get `anthropic_check_model` (`claude-sonnet-5`), routed per agent
in `services/generation.model_for`:

| Agent | Model | Why |
|---|---|---|
| `design`, `copywriter`, `designer` | Opus 5.5 | The design and the words are the thing being sold. |
| `claim-checker` | Sonnet 5 | A bounded audit against catalogue rows, and the most output-heavy agent there is. |
| `design-critic` | Sonnet 5 | A rubric with a schema at the end — **but see the caveat below.** |
| `design-comparer` | Sonnet 5 | Better, equal or worse against one reference. |
| library tagging, import derivation | Sonnet 5 | Description, not judgement. |
| image cataloguing | Haiku 4.5 | Unchanged: "what is this a photograph of". |

**The caveat, and it is not small.** The critic's calibration — that it
separates sent emails from a broken render, 6/6 against 4–5/6 on the measured
criteria — was measured with the critic running on Opus 5.5. Moving it to
Sonnet invalidates that measurement until calibration is re-run on Sonnet.
The scores are the evidence for every claim about the design pipeline, so the
rule is: re-calibrate, and if separation does not survive, the critic goes
back to the expensive model and the saving is not worth having.

---

## 10. Collecting, before the import UI exists

Emails arrive in a shared folder, named `brand_type_date.png`, with the HTML
beside them as `brand_type_date.html` where it could be saved. Batches are
imported from the folder; the filename carries `source_brand` and a first
guess at `email_type`, and the date says whether a design is current.

The folder is the first interface on purpose — it is a day of work less than
a UI, and it is the same path the UI will call. **An admin upload button on
the Library page comes later**, once the flow has been run over a few batches
and its failure modes are known: a screenshot that is three emails stitched
together, a spec that will not compile, a tag that is confidently wrong.
