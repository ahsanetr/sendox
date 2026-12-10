"""Five emails of five kinds, for brands the reference library has never seen.

    uv run python scripts/side_by_side.py            # estimate only
    uv run python scripts/side_by_side.py --run      # build them

The design pipeline is shown reference emails as a moodboard, and three of
the brands it is usually tried on are the brands those references came from.
This is the other case: a sale, a launch, a newsletter, a product story and
a welcome, each for a shop with no email of its own in the library, so
whatever comes out was designed and not remembered.

Each email goes through what production does — the single creative pass, the
claim check, and QA in both layers — and is then photographed as it was left:
at 600px, at 375px, and beside the approved design QA held it against. One
picture per email is written to `var/side-by-side/`, with an `index.html` to
page through them and a `runs.json` of scores and cost.

A brief is an intent and a slot filled from the brand's own catalogue, as in
`design_eval.json`: no sentence here was written for a particular shop.
"""

from __future__ import annotations

import asyncio
import html
import io
import json
import sys
import uuid
from pathlib import Path
from typing import Any

from design_eval import Run, collect, fill, generate
from sqlalchemy import text

from sendox_api.config import Settings
from sendox_api.db import get_sessionmaker, global_session, tenant_session
from sendox_api.design import shots
from sendox_api.models import EmailRender, Message

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "var" / "side-by-side"

# What one email costs to build and look at, measured over the December runs.
DOLLARS_PER_EMAIL = 0.50
ASK_ABOVE_DOLLARS = 5.0

# The five: a kind of email, the shop it is for (by the host its workspace
# was built from), the intent, and the slot the brand's own data fills.
BRIEFS: tuple[tuple[str, str, str, str], ...] = (
    ("sale", "brooklinen.com", "an email for the sale on {slot}", "reduced_or_popular"),
    ("launch", "hears.com", "an email introducing {slot}", "most_described:1"),
    (
        "newsletter",
        "colourpop.com",
        "a newsletter about {slot}, with no offer and no discount",
        "what_you_sell",
    ),
    (
        "product-story",
        "brooklinen.com",
        "tell the story of {slot}: what it is made of and why it is worth having. No offer",
        "most_described:0",
    ),
    (
        "welcome",
        "hears.com",
        "a welcome email for somebody who has just subscribed: who we are and where to start. "
        "No discount",
        "",
    ),
)


def most_described(settings: Settings, tenant: uuid.UUID, rank: int) -> str:
    """A product the shop has the most to say about, with a photograph.

    A story or a launch needs something to tell: the product whose own page
    says most is the one an email can be written about without inventing.
    Not on sale, so the brief is not quietly a sale brief.
    """
    with tenant_session(settings, tenant) as session:
        rows = session.execute(
            text(
                "select title from products where image_url is not null "
                "and coalesce(on_sale, false) = false "
                "order by length(coalesce(description, '')) desc, title limit :n"
            ),
            {"n": rank + 1},
        ).all()
    return str(rows[rank].title) if len(rows) > rank else ""


def slot_for(settings: Settings, tenant: uuid.UUID, needs: str) -> str:
    if needs.startswith("most_described:"):
        return most_described(settings, tenant, int(needs.split(":")[1]))
    return fill(settings, tenant, needs)


def workspace_for(settings: Settings, host: str) -> tuple[str, uuid.UUID] | None:
    """The best-stocked workspace built from this shop."""
    from urllib.parse import urlparse

    with get_sessionmaker(settings)() as session:
        rows = session.execute(text("select id, name, source_url from tenants")).all()
    best: tuple[int, str, uuid.UUID] | None = None
    for row in rows:
        if (urlparse(row.source_url or "").netloc or "").removeprefix("www.") != host:
            continue
        with tenant_session(settings, row.id) as session:
            count = int(session.execute(text("select count(*) from products")).scalar() or 0)
        if best is None or count > best[0]:
            best = (count, row.name, row.id)
    return (best[1], best[2]) if best and best[0] else None


def in_library(settings: Settings, name: str) -> bool:
    """Whether the reference library holds an email from this brand."""
    first = name.split()[0].lower()
    with global_session(settings) as session:
        slugs = session.execute(
            text("select slug from email_templates where kind = 'reference'")
        ).scalars()
        return any(str(slug).startswith(first) for slug in slugs)


# The studio brief the production build of 9 December was made from, for a
# brand that *is* in the library: built beside the five so the same build can
# be compared before and after. `--with-studio` adds it.
STUDIO = ("studio", "bosant.no", "30% off all putetrekk this weekend", "")


def planned(settings: Settings) -> list[Run]:
    runs: list[Run] = []
    # `--studio-brief=...` builds the studio email from another sentence.
    said = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--studio-brief=")), "")
    studio = (STUDIO[0], STUDIO[1], said or STUDIO[2], STUDIO[3])
    briefs = (*BRIEFS, studio) if "--with-studio" in sys.argv else BRIEFS
    for kind, host, intent, needs in briefs:
        found = workspace_for(settings, host)
        if found is None:
            print(f"  (no workspace with a catalogue was built from {host})")
            continue
        name, tenant = found
        if kind != STUDIO[0] and in_library(settings, name):
            print(f"  ({name} has emails in the library, so it is not used here)")
            continue
        slot = slot_for(settings, tenant, needs) if needs else ""
        if needs and not slot:
            print(f"  ({name} has nothing to fill a {kind} brief with)")
            continue
        runs.append(
            Run(brand=name, tenant=str(tenant), brief_type=kind, brief=intent.format(slot=slot))
        )
    return runs


def _sheet(pictures: list[tuple[str, bytes]], height: int = 2400) -> bytes:
    """The pictures side by side, top-aligned, each under its own label."""
    from PIL import Image, ImageDraw

    opened = []
    for label, data in pictures:
        image = Image.open(io.BytesIO(data)).convert("RGB")
        if image.size[1] > height:
            image = image.crop((0, 0, image.size[0], height))
        opened.append((label, image))
    gap, top = 40, 44
    width = sum(image.size[0] for _, image in opened) + gap * (len(opened) + 1)
    tall = max(image.size[1] for _, image in opened) + top + gap
    sheet = Image.new("RGB", (width, tall), (238, 238, 234))
    draw = ImageDraw.Draw(sheet)
    left = gap
    for label, image in opened:
        draw.text((left, 16), label, fill=(40, 40, 40))
        sheet.paste(image, (left, top))
        left += image.size[0] + gap
    buffer = io.BytesIO()
    sheet.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def photograph(settings: Settings, run: Run, number: int) -> dict[str, Any]:
    """The email as QA left it, beside the design it was held against."""
    from sendox_api.services import designer

    with tenant_session(settings, uuid.UUID(run.tenant)) as session:
        render = session.get(EmailRender, uuid.UUID(run.render_id))
        message = session.get(Message, uuid.UUID(run.message_id))
        if render is None or message is None:
            return {}
        page, stored = render.html, render.spec
        subjects, preheader = list(message.subject_variants or []), message.preheader or ""
        rounds = session.execute(
            text(
                "select round, total, passed, repairs, findings from email_reviews "
                "where render_id = :id order by round"
            ),
            {"id": render.id},
        ).all()

    name = f"{number}-{run.brand.split()[0].lower()}-{run.brief_type}"
    taken = shots.take(settings, page, OUT / "raw" / name)
    pictures = [(f"{shot.width}px", Path(shot.path).read_bytes()) for shot in taken]
    reference_name = ""
    if stored:
        from sendox_api.design.spec import EmailSpec

        reference, reference_name = designer._nearest_reference(
            settings, EmailSpec.model_validate(stored)
        )
        if reference is not None:
            pictures.append((f"held against: {reference_name}", reference.data))
    (OUT / f"{name}.png").write_bytes(_sheet(pictures))
    (OUT / f"{name}.html").write_text(page, encoding="utf-8")
    return {
        "file": f"{name}.png",
        "html": f"{name}.html",
        "subjects": subjects,
        "preheader": preheader,
        "reference": reference_name,
        "rounds": [
            {
                "round": row.round,
                "total": row.total,
                "passed": row.passed,
                "repairs": row.repairs,
                "open": [
                    f"{f.get('criterion')}: {f.get('note')}"
                    for f in (row.findings or [])
                    if f.get("status") == "open"
                ],
            }
            for row in rounds
        ],
    }


def index(rows: list[dict[str, Any]]) -> str:
    cards = []
    for row in rows:
        looks = "; ".join(
            f"look {r['round']}: {r['total']}/16{' passed' if r['passed'] else ''}"
            for r in row.get("rounds", [])
        )
        fixes = "".join(
            f"<li>{html.escape(str(note))}</li>"
            for r in row.get("rounds", [])
            for note in r.get("repairs") or []
        )
        still = "".join(
            f"<li>{html.escape(str(note))}</li>"
            for r in row.get("rounds", [])[-1:]
            for note in r.get("open") or []
        )
        cards.append(
            f"<section><h2>{html.escape(row['brand'])} — {html.escape(row['brief_type'])}</h2>"
            f"<p><b>Brief:</b> {html.escape(row['brief'])}</p>"
            f"<p><b>Subject:</b> {html.escape(' | '.join(row.get('subjects') or []))}<br>"
            f"<b>Preheader:</b> {html.escape(row.get('preheader') or '')}</p>"
            f"<p>{html.escape(looks)} · checks: {html.escape(row.get('verdict') or 'none')} · "
            f"${row.get('dollars', 0):.2f} · {row.get('seconds', 0):.0f}s</p>"
            + (f"<p>Fixed by QA:</p><ul>{fixes}</ul>" if fixes else "")
            + (f"<p>Still open:</p><ul>{still}</ul>" if still else "")
            + (f"<p class=err>{html.escape(row['error'])}</p>" if row.get("error") else "")
            + (
                f'<a href="{row["file"]}"><img src="{row["file"]}" loading="lazy"></a>'
                if row.get("file")
                else ""
            )
            + "</section>"
        )
    return (
        '<!doctype html><meta charset="utf-8"><title>Side by side</title>'
        "<style>body{font:15px/1.5 system-ui;margin:32px;background:#f3f3ef;color:#222}"
        "section{margin:0 0 64px}img{max-width:100%;border:1px solid #ddd}"
        ".err{color:#a00}</style><h1>Five briefs, brands outside the library</h1>" + "".join(cards)
    )


async def main() -> None:
    settings = Settings()
    runs = planned(settings)
    estimate = len(runs) * DOLLARS_PER_EMAIL
    print(f"{len(runs)} emails, about ${estimate:.2f} at ${DOLLARS_PER_EMAIL:.2f} each:")
    for run in runs:
        print(f"  {run.brand:12} {run.brief_type:14} {run.brief}")
    if "--run" not in sys.argv:
        print("estimate only; pass --run to build them")
        return
    if estimate > ASK_ABOVE_DOLLARS and "--approved" not in sys.argv:
        print(f"over ${ASK_ABOVE_DOLLARS:.0f}: not run without --approved")
        return
    reason = shots.available(settings)
    if reason:
        print(f"cannot photograph the emails: {reason}")
        return

    OUT.mkdir(parents=True, exist_ok=True)
    # `--only sale,newsletter` builds those again and keeps the rest as they were.
    only = next((a.split("=", 1)[1].split(",") for a in sys.argv if a.startswith("--only=")), [])
    kept = OUT / "runs.json"
    rows: list[dict[str, Any]] = (
        json.loads(kept.read_text(encoding="utf-8")) if only and kept.is_file() else []
    )
    for number, run in enumerate(runs, start=1):
        if only and run.brief_type not in only:
            continue
        rows = [row for row in rows if row.get("brief_type") != run.brief_type]
        await generate(settings, run.brand, uuid.UUID(run.tenant), run, review_here=True)
        collect(settings, run)
        row = run.as_dict()
        if run.render_id:
            row.update(await asyncio.to_thread(photograph, settings, run, number))
        row["number"] = number
        rows.append(row)
        rows.sort(key=lambda item: item.get("number", 0))
        print(
            f"{number}. {run.brand} {run.brief_type}: {run.total}/16 "
            f"{'passed' if run.passed else 'held'} · {run.verdict or run.error[:80]} · "
            f"${run.dollars:.2f} · {run.seconds:.0f}s"
        )
        (OUT / "runs.json").write_text(
            json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        (OUT / "index.html").write_text(index(rows), encoding="utf-8")
    print(f"total ${sum(row.get('dollars', 0) for row in rows):.2f}; written to {OUT}")


if __name__ == "__main__":
    asyncio.run(main())
