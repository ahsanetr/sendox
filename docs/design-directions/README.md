# Three directions for the app UI

Static mockups of the Messages review screen — the densest screen in the
product, so a direction that survives here survives anywhere. Same content in
all three, taken from a real generation.

Open the `.html` files in a browser. The `.png`s are what they look like at
1440px.

## What the audit found

The current UI trips five patterns the `redesign-existing-projects` skill
flags as generic:

| Finding | Where |
|---|---|
| Inter everywhere | `layout.tsx`, every screen |
| Indigo `#4f46e5` — the blue/purple "AI" fingerprint | `globals.css` `--primary` |
| Lucide icons exclusively | every component |
| Pill badges for every status | `primitives.tsx` `Pill` |
| No motion beyond colour transitions | everywhere |

All three directions drop indigo. All three replace the pill. They differ in
what they replace them *with*.

## A — Press

Editorial. Warm paper ground, Fraunces for display, Inter Tight for UI,
JetBrains Mono for every number. Deep ink green as the single accent. No cards
at all: sections are separated by rules and whitespace, which is what the skill
recommends when elevation is not communicating hierarchy. Status is a square
dot and a word.

Reads as a considered instrument. Highest ceiling, furthest from the approved
design, and the serif is a real commitment.

## B — Console

Dark operations tool. Tinted near-black, IBM Plex Sans with Plex Mono carrying
all data, a single amber accent, a 64px icon rail instead of the 240px sidebar,
36px dense rows, and a grain overlay to break the flatness. Quota and region
live in the top bar.

Reads as a serious piece of infrastructure. Best fit for what the product
actually is — a review queue with statuses, counters and a send pipeline.
Riskiest if the examiner expects a conventional SaaS dashboard.

## C — Studio

Warm light. Plus Jakarta Sans throughout, muted teal accent, 14px radii,
shadows tinted with the canvas hue rather than black, generous whitespace,
tabular figures. Closest in shape to what exists; materially more crafted.

Lowest risk, lowest ceiling. Nothing in `module_status.json` becomes untrue if
this one wins.
