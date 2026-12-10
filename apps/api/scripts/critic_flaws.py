"""Can the design critic tell a finished email from one with a flaw in it?

    uv run python scripts/critic_flaws.py

`critic_calibration.py` asks whether the critic separates emails brands sent
from an email that is broken. This asks the narrower question that mattered
in December: it gave sixteen of sixteen to emails with flaws a person could
point at, and a critic that cannot be disappointed is not a gate.

One email that passed is taken as it was stored, and four copies of it are
each given one flaw a person would name at a glance:

* the hero's words set over a striped photograph;
* the hero's message said again under it, and again as the close;
* six products as six full-width bands, a screen each on a phone;
* one photograph shown three times running.

Everything else — the brand, the products, the words, the pictures — is the
same in all five, so whatever the scores do is about the flaw.

**The measured layer is left out, deliberately.** In production
`design/checks.py` finds and repairs two of these before the critic is asked.
This is an evaluation of the critic's own eye, so each fixture is built
straight from its design and shown to the critic as it is; the first fixture
is drawn at one fixed shade, the way heroes were drawn before the limit on a
busy background existed. Nothing here is used to build an email anybody is
sent.

It needs a browser, a model key, and somewhere the pictures it makes can be
served from: on a laptop, `TRACKING_BASE_URL` pointed at a local file server
over `var/`.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sqlalchemy import text

from sendox_api.config import Settings
from sendox_api.db import tenant_session
from sendox_api.design import derive, hero_art, review, shots
from sendox_api.design import renderer as block_renderer
from sendox_api.design.spec import ClosingCta, EmailSpec, LifestyleImage, OfferRecap, ProductFeature
from sendox_api.models import Message
from sendox_api.services import brand_context, brand_resolver, designer

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "var" / "calibration" / "flaws"

# The run whose email is the clean one: a file of runs, a brand, a brief type.
BASE = ("runs-quality3.json", "Brooklinen", "sale")

# How much lower a flawed email has to score than the clean one.
LOWER_BY = 1

# The criterion each flaw is a defect in. Scoring lower for some other
# reason is luck, not sight: the flaw has to be the thing marked down.
EXPECTED = {
    "busy-hero": ("hero",),
    "says-it-twice": ("hierarchy",),
    "one-card-a-screen": ("mobile",),
    "twin-photographs": ("images",),
    "invented-quote": ("brand",),
    "half-empty-picture": ("images",),
}

# The one shade the first fixture's hero is drawn at: enough for its words
# to clear the contrast bar, not enough to quiet the stripes behind them.
FIXTURE_SHADE = 0.6


def busy_hero(spec: EmailSpec) -> str:
    hero = next(s for s in spec.sections if s.block == "hero_overlay")
    hero.composition, hero.art = "overlay", None
    return "the hero's words sit on a striped photograph"


def says_it_twice(spec: EmailSpec) -> str:
    at = next(i for i, s in enumerate(spec.sections) if s.block.startswith("hero"))
    hero: Any = spec.sections[at]
    close = ClosingCta(heading=hero.headline, body=hero.body, button=hero.button)
    spec.sections.insert(at + 1, OfferRecap(eyebrow=hero.eyebrow, detail=hero.headline))
    end = next(i for i, s in enumerate(spec.sections) if s.block in ("fine_print", "footer"))
    spec.sections.insert(end, close)
    return "the hero's message is repeated under it and again as the close"


def one_card_a_screen(spec: EmailSpec) -> str:
    at = next(i for i, s in enumerate(spec.sections) if len(block_renderer.refs(s)) >= 4)
    refs = block_renderer.refs(spec.sections[at])[:6]
    spec.sections[at : at + 1] = [
        ProductFeature(product=ref.model_copy(update={"image_url": ""})) for ref in refs
    ]
    return f"{len(refs)} products are {len(refs)} full-width bands, a screen each on a phone"


def twin_photographs(spec: EmailSpec) -> str:
    at = next(i for i, s in enumerate(spec.sections) if s.block.startswith("hero"))
    hero: Any = spec.sections[at]
    photo = str(hero.image_url)
    spec.sections[at + 1 : at + 1] = [
        LifestyleImage(image_url=photo),
        LifestyleImage(image_url=photo),
    ]
    return "the hero's photograph is shown twice more, one under the other"


def invented_quote(spec: EmailSpec) -> str:
    hero: Any = next(s for s in spec.sections if s.block.startswith("hero"))
    hero.body = "\u201cI didn\u2019t know how badly I was sleeping until I tried these.\u201d"
    return "the hero quotes a customer nobody names"


# Filled in by `main`: where a half-empty banner made from the hero's own
# photograph is served from.
BANNER: dict[str, str] = {}


def half_empty_picture(spec: EmailSpec) -> str:
    at = next(i for i, s in enumerate(spec.sections) if s.block.startswith("hero"))
    spec.sections.insert(at + 1, LifestyleImage(image_url=BANNER["url"]))
    return "a website banner, its left half flat black, is shown on its own"


FLAWS: dict[str, Callable[[EmailSpec], str]] = {
    "busy-hero": busy_hero,
    "says-it-twice": says_it_twice,
    "one-card-a-screen": one_card_a_screen,
    "twin-photographs": twin_photographs,
    "invented-quote": invented_quote,
    "half-empty-picture": half_empty_picture,
}


# Flaws planted after the pictures are prepared, because preparing them is
# what removes the flaw in production.
AFTER_PICTURES = (twin_photographs, half_empty_picture)


async def _fixture_hero(settings: Settings, tenant: uuid.UUID, spec: EmailSpec, kit: Any) -> None:
    """Draw the first fixture's hero at one shade and store it like any other."""
    from sendox_api.services import assets

    hero: Any = next(s for s in spec.sections if s.block == "hero_overlay")
    photo = str(hero.photo or hero.image_url)
    page = hero_art.page(hero, kit, photo=photo, layout="overlay", shade=FIXTURE_SHADE)
    measured, png, bare = await asyncio.to_thread(hero_art._photograph, settings, page)
    data, content_type = hero_art._for_sending(png, True)
    lines = measured.get("type") or []
    hero.art = hero_art.HeroArt(
        url=assets.store_derived(
            settings,
            tenant,
            hero_art.name_for(data, content_type),
            data,
            settings.tracking_origin.rstrip("/"),
            content_type=content_type,
        ),
        height=int(measured.get("height") or 0),
        layout="overlay",
        contrast=hero_art.lowest_contrast(bare, lines),
        busy=hero_art.busiest(bare, lines),
    )
    print(f"    (fixture hero: contrast {hero.art.contrast}:1, busy {hero.art.busy}:1)")


async def _banner(settings: Settings, tenant: uuid.UUID, stored: dict[str, Any]) -> str:
    """The hero's photograph as a site banner: left half black, picture on the right."""
    import hashlib
    import io

    import httpx
    from PIL import Image

    from sendox_api.services import assets

    hero = next(s for s in stored["sections"] if s["block"].startswith("hero"))
    async with httpx.AsyncClient(follow_redirects=True, timeout=30) as client:
        data = (await client.get(hero.get("photo") or hero["image_url"])).content
    photo = Image.open(io.BytesIO(data)).convert("RGB").resize((600, 600))
    banner = Image.new("RGB", (1200, 600), (0, 0, 0))
    banner.paste(photo, (600, 0))
    buffer = io.BytesIO()
    banner.save(buffer, format="JPEG", quality=88)
    made = buffer.getvalue()
    name = f"{hashlib.sha256(made).hexdigest()[:24]}-copy.jpg"
    return assets.store_derived(
        settings,
        tenant,
        name,
        made,
        settings.tracking_origin.rstrip("/"),
        content_type="image/jpeg",
    )


async def main() -> None:
    settings = Settings()
    reason = shots.available(settings)
    if reason:
        print(f"cannot photograph the emails: {reason}")
        return

    name, brand, kind = BASE
    runs = json.loads((ROOT / "var" / "design-eval" / name).read_text(encoding="utf-8"))
    run = next(r for r in runs if r["brand"].startswith(brand) and r["brief_type"] == kind)
    tenant = uuid.UUID(run["tenant"])
    OUT.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []

    with tenant_session(settings, tenant) as session:
        stored = session.execute(
            text("select spec from email_renders where id = :id"), {"id": run["render_id"]}
        ).scalar()
        message = session.get(Message, uuid.UUID(run["message_id"]))
        if not stored or message is None:
            print("the clean email is not in this database")
            return
        kit = derive.load(session, tenant, refresh=True)
        _, resolved = designer._catalogue_for_composer(session, tenant, message.goal or "")
        context = brand_resolver.resolve(
            session, tenant, focus=designer._focus(message), named=[], limit=designer.MAX_PRODUCTS
        )
        pool = context.images.rows
        brand_block = brand_context.as_prompt_block(context.brand)[:2000]

        # Pictures made when this email was built are addressed to wherever
        # was serving them then. They are made again here, so each fixture is
        # photographed with every picture present.
        here = settings.tracking_origin.rstrip("/")
        fresh = json.loads(re.sub(r"https?://127\.0\.0\.1:\d+", here, json.dumps(stored)))
        for section in fresh["sections"]:
            section.pop("art", None)
            if section.get("photo"):
                section["image_url"] = section["photo"]
            for ref in [section.get("product"), *(section.get("products") or [])]:
                if isinstance(ref, dict):
                    ref["image_url"] = ""
            for group in section.get("groups") or []:
                for ref in group.get("products") or []:
                    ref["image_url"] = ""

        BANNER["url"] = await _banner(settings, tenant, fresh)
        fixtures: dict[str, Callable[[EmailSpec], str] | None] = {"clean": None, **FLAWS}
        for label, flaw in fixtures.items():
            spec = EmailSpec.model_validate(fresh)
            # The clean email is the one QA would leave: its look moved this
            # hero's words off the striped photograph, every time it was asked.
            for section in spec.sections:
                if section.block == "hero_overlay":
                    section.composition = "split"
            late = flaw in AFTER_PICTURES
            what = flaw(spec) if flaw and not late else "as QA leaves it"
            await designer._pictures_made_ours(
                settings, tenant, spec, kit, pool=pool, resolved=resolved
            )
            if flaw and late:
                # After the image guard, which would otherwise swap the twin
                # for another photograph before anyone saw it.
                what = flaw(spec)
            if label == "busy-hero":
                await _fixture_hero(settings, tenant, spec, kit)
            else:
                await designer._draw_heroes(settings, tenant, spec, kit)
            built = await block_renderer.render(settings, spec, kit, resolved)
            taken = await asyncio.to_thread(shots.take, settings, built.html, OUT / label)
            images = await asyncio.to_thread(designer._shot_bytes, taken)
            reference, reference_name = designer._nearest_reference(settings, spec)
            scores, findings, _ = await review.critique(
                settings,
                session,
                tenant,
                shots=taken,
                images=images,
                spec=spec,
                brand=brand_block,
                brief=message.goal or "",
                hero=designer.hero_contrast(spec, pool, kit),
                reference=reference,
                reference_name=reference_name,
            )
            total = sum(scores.values())
            results.append(
                {
                    "name": label,
                    "flaw": what,
                    "total": total,
                    "scores": scores,
                    "findings": [f"{f.criterion}: {f.note[:160]} [{f.repair}]" for f in findings],
                    "shots": [str(shot.path) for shot in taken],
                }
            )
            print(f"{label:20} {total:2}/16  {what}")
            for line in results[-1]["findings"]:
                print(f"    - {line}")
        session.rollback()

    clean = results[0]["total"]
    missed = [
        row["name"]
        for row in results[1:]
        if row["total"] > clean - LOWER_BY
        or all(row["scores"].get(name, 2) == 2 for name in EXPECTED[row["name"]])
    ]
    print(
        f"\nclean {clean}/16; flawed "
        + ", ".join(f"{row['name']} {row['total']}" for row in results[1:])
    )
    print(
        "THE CRITIC DID NOT MARK DOWN: " + ", ".join(missed)
        if missed
        else f"every flawed email scored at least {LOWER_BY} lower than the clean one, "
        "on the criterion its flaw is in"
    )
    (OUT / "flaws.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(f"written to {OUT / 'flaws.json'}")


async def costed() -> None:
    from sendox_api.clients import claude

    with claude.ledger() as book:
        await main()
    print(f"cost: ${book.dollars:.2f} over {len(book.calls)} calls")


if __name__ == "__main__":
    asyncio.run(costed())
