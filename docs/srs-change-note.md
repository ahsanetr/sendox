# SRS change note: two requirements reinterpreted, none removed

**Date:** 7 December 2026 · **Against:** `Sendox_SRS_Final.docx`, modules M10
and M11 · **Status:** proposed, pending supervisor confirmation

Two functional requirements were written in 2026 against an assumption that
the implementation has since outgrown: that an email is assembled by picking a
template and filling fixed slots. Nothing is being dropped. Both requirements
are met, by a mechanism the original wording did not anticipate, and this note
records the reinterpretation so the deviation is deliberate and auditable
rather than discovered in a diff.

The underlying reason is the same in both cases. The SRS describes a system
that chooses between a fixed set of shapes. What we have built derives the
shape from the brand's own data and from a library of real reference emails —
so a brand we have never seen gets an email designed for it, rather than the
nearest of twelve pre-built ones with its logo dropped in. The requirement's
*intent* — "the email must be well-designed and well-structured" — is served
better by the new reading. The requirement's *letter* described one way to get
there.

---

## 1. M11 FE-1 and FE-2 — the template library

### As written

> **FE-1:** Library of 12–15 pre-built responsive MJML layouts covering common
> e-commerce email types.
>
> **FE-2:** AI-driven layout selection based on email purpose (announcement,
> abandoned cart, product showcase, etc.).

### New interpretation

**The reference library *is* the template library.** The 12–15 artefacts exist
and are version-controlled; they are *reference emails* rather than *layout
skeletons*, and the Design Agent **selects from and blends them** rather than
filling one in.

Concretely:

- The library is `design/references.py` (reference `EmailSpec`s with their own
  brand kits in `design/reference_kits.py`) plus the operator-managed entries
  in the `email_templates` table — **14 real references today.**

  An earlier version of this note said 26, which was the row count of
  `email_templates` and counted the 12 **archetypes** as references. They are
  not references: an archetype is a description of a campaign type, a
  reference is an email a brand actually sent. Against FE-1 the number is 14,
  which meets 12–15 by count and no more than meets it.

  A second number matters more than the first: **6 of the 14 have an
  `EmailSpec`.** The other 8 are a screenshot and a prose description of
  their structure, so they can be looked at but not borrowed from
  structurally — a moodboard of six references in the December runs carried
  six pictures and three specs. The blending mechanism this section defends
  is therefore drawing on 6 candidates, not 14.

  The 14 are also **one industry** (13 home textiles, 1 home fragrance; three
  Nordic brands) and **eight of them are sale emails**, with no launch and no
  newsletter in the library at all. FE-1 asked for "common e-commerce email
  types"; by type the library covers six of them and misses launch,
  newsletter, welcome, post-purchase, back-in-stock and cart abandonment.
  `docs/reference-library-plan.md` is the plan to close that, and the
  evaluation reports per brief type so the cost of the gap is visible rather
  than argued about.
- Selection happens in `design/inspiration.py`: the brief retrieves
  candidates, which are then re-ranked for **diversity** by Maximal Marginal
  Relevance (λ = 0.6, k = 6) with a near-duplicate guard. Each selected
  reference reaches the model as its description and a thumbnail image, and
  its spec where it has one.
- Blending happens in `design/composer.py`: the model writes a design plan
  naming, per section, which reference each idea was borrowed from and why.
  `design/plan.py` enforces `MIN_REFERENCES = 2` and rejects a plan whose
  block sequence is within 0.75 normalised edit distance of any single
  reference — so copying one template is a *failure condition*, not the
  mechanism.

So FE-2's "AI-driven selection based on email purpose" is implemented, with
the selection widened from *one layout* to *several references*, and a blend
step after it.

### Reason

A fixed layout library cannot be brand-agnostic. Twelve skeletons encode
twelve sets of design decisions — where the hero sits, how many products per
row, whether there is a testimonial band — and those decisions belong to
whoever drew the skeletons, not to the brand. Every brand routed through them
converges on the same dozen shapes, which is the thing a merchant can already
get from Klaviyo.

It is also the difference between the project being a template filler and
being a design agent, which is the contribution the project claims.

### How we will prove it

From the evaluation set (7 brands × 4 brief types = 28 runs):

- **Reference diversity** scored 0–2: a run scores 2 only when the plan
  borrows from ≥2 *visibly different* references. Target: no zeros.
- **Design quality** scored 0–2 by a human, where 0 is "broken or
  template-looking". Target: mean ≥ 1.5.
- A structural check that no two of the 28 renders share a block sequence —
  i.e. the 28 emails are not twelve shapes reused.

Failure of the reinterpretation would look like: plans that consistently
borrow from one reference, or 28 renders collapsing onto a handful of block
sequences. Both are measurable, and both are reported per brand so "works for
one brand" cannot be mistaken for success.

---

## 2. M10 FE-3 — the body copy structure

### As written

> **FE-3:** Body copy generator producing structured email content: hook,
> value proposition, social proof and CTA.

### New interpretation

**`hook / value / proof / close` becomes a rubric criterion that the critic
checks, not a fixed output schema the generator must fill.**

Today `services/copywriter.py:305` parses the model's reply into exactly those
four keys, and line 356 warns when `hook` is empty. Under the new reading:

- The **design plan states what each section needs** — an opening that earns
  the next line, a sourced claim, a reason to act — and the copy is written to
  *those* slots, which differ per email.
- The four concepts survive as **evaluation criteria**. The critic asks
  whether the email opens with something that earns attention, whether it
  states a value, whether its claims are evidenced, and whether it closes into
  an action. An email can satisfy all four without having four fields.

The requirement is therefore still checked on every generation — more
strictly, because a rubric can judge whether a hook *works*, where a schema
can only confirm a key is non-empty.

### Reason

A newsletter and a flash sale are not the same shape, and neither is a
one-product launch. Forcing all three into four named boxes produces emails
that read as filled-in forms: the "social proof" slot invents a testimonial
when the brand has none, and the "hook" slot pads when the offer is the hook.

It also conflicts with the factual-truth rule we are keeping as a hard
constraint. A schema that *requires* a proof field pressures the model to
produce one whether or not a sourced fact exists. A rubric that *scores*
evidence rewards it when it is real and penalises invention.

### Reason this is the safer direction, not the looser one

Fixed rules are retained exactly where they protect the merchant:

- **Factual truth.** Prices, discounts, stock claims, deadlines and policy
  statements must trace to a catalogue row or a crawled page. Enforced by
  `services/claim_check.py` and the approval layer (M12 FE-1), which this
  change does not touch.
- **Email-client constraints.** Table layout, inline styles, 600px columns,
  mobile stacking, no SVG in `<img>`, alt text, a plain-text part. Enforced by
  the renderer and the block library.

What becomes dynamic is *composition and structure*. What stays fixed is
*truth and deliverability*.

### How we will prove it

- **Factual truth** scored 0–2 across all 28 runs, where 0 is any unsourced
  price, discount or claim. Target: **no zeros**, which is a stricter bar than
  the current schema achieves.
- **On-brief** scored 0–2, specifically testing the **newsletter** brief type
  — the one the four-part schema fits worst — across all 7 brands.
- A before/after comparison on the same brief: current schema output beside
  rubric-checked output, for a supervisor to read side by side.

---

## 3. What is not changing

| Requirement | Status |
|---|---|
| M11 FE-3 brand styling injection | unchanged, built (`design/derive.py`) |
| M11 FE-4 product block auto-population | unchanged, built |
| M11 FE-5 MJML→HTML compilation | unchanged, built |
| M11 FE-6 plain-text generation | unchanged, built |
| M11 FE-7 desktop/mobile preview | unchanged, built |
| M10 FE-1 3–5 subject variants | unchanged, built and checked |
| M10 FE-2 preheader | unchanged, built |
| M10 FE-6 personalisation tokens | unchanged, built |
| M12 (all) validation and approval | unchanged — and the reason §2 is safe |

No requirement is withdrawn. No module is descoped. Two mechanisms are
reinterpreted, both in the direction of less hardcoding and more measurement.

---

## 4. Record of the decision

- Raised by the project owner on 7 December 2026 after an audit of the
  pipeline (`docs/design-pipeline-context.md`) found both mechanisms
  hardcoded and traced each to its requirement.
- Decision: **do not remove requirements; reinterpret and document.**
- Implementation of §1 (retire the fixed layouts) and §2 (drop the fixed copy
  schema) is **held** pending supervisor confirmation of this note. The
  brand-context work the pipeline depends on proceeds independently.
- Evidence will be the evaluation results described above, reported per brand
  and per brief type.
