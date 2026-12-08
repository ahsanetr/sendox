"""Does the design critic agree with a person about what is good?

    uv run python scripts/critic_calibration.py

A model grading the work of a model from the same family is not automatically
trustworthy, and its scores are the evidence for every claim about the design
pipeline. So before those scores are believed it is shown emails whose quality
is not in dispute, and asked to score them the way it scores everything else:

* **Golden** — real emails these brands designed and sent, kept in the
  reference library as screenshots. These should land near the top.
* **Known bad** — an email the pipeline produced early on, with a hole under
  the logo, a hero cropped to a sliver of ceiling and two enormous stacked
  cards. This should land clearly lower.

If they do not separate, the rubric is not measuring design and nothing
downstream of it means anything.

**Both sides are judged the same way**, from one desktop photograph. An
earlier version of this rendered the reference *specs* with another brand's
products, and the critic scored them 4 and 9 of 16 — correctly, because what
it was shown had a clipped headline, a hero collapsed into a strip, and copy
promising bath mats above photographs of bed sheets. A reference's design
cannot be separated from the words and products it was drawn around, so that
fixture was measuring itself.

`mobile` is uninformative here — there is no phone photograph of a sent email
— and it is uninformative for both sides equally, so the comparison is made on
the other seven criteria and reported as a score out of 14.

Nothing here changes the rubric. A calibration that tunes the thing it is
calibrating is a calibration of nothing.
"""

from __future__ import annotations

import asyncio
import io
import json
import tempfile
import uuid
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import text

from sendox_api.config import Settings
from sendox_api.db import get_sessionmaker, global_session, tenant_session
from sendox_api.design import review, shots

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "var" / "calibration"

# Emails these brands sent, kept as screenshots in the reference library.
# Named rather than taken at random, so two runs are comparable.
GOLDEN = (
    "bosant-multi-collection-sale",
    "bosant-archive-sale-colorways",
    "flomel-candle-collection-promo",
)

# An early render of the laken brief.
KNOWN_BAD = ROOT / "var" / "renders" / "bosant-laken-v1.html"

# Enough of a gap to say the critic can tell them apart.
MEANINGFUL = 3


def golden_images(settings: Settings) -> list[tuple[str, bytes]]:
    """The sent emails, downloaded. Skips any whose screenshot is not served."""
    with global_session(settings) as session:
        rows = session.execute(
            text(
                "select slug, image_url from email_templates "
                "where kind = 'reference' and image_url is not null"
            )
        ).all()
    by_slug = {row.slug: row.image_url for row in rows}

    found: list[tuple[str, bytes]] = []
    with httpx.Client(timeout=30.0, follow_redirects=True) as client:
        for slug in GOLDEN:
            url = by_slug.get(slug) or ""
            if not url.startswith("http"):
                print(f"  ({slug} has no servable screenshot)")
                continue
            try:
                answer = client.get(url)
                answer.raise_for_status()
            except httpx.HTTPError as exc:
                print(f"  ({slug}: {type(exc).__name__})")
                continue
            found.append((slug, answer.content))
    return found


def as_shot(data: bytes) -> shots.Shot:
    """One screenshot, described honestly.

    A sent email arrives here as a picture rather than as a page, so there is
    no layout to measure: no overflow, no gaps, no wrapped buttons. Saying so
    is the point — an empty measurement block is not the same as a clean one,
    and the critic is told which it is looking at.
    """
    from PIL import Image as Pillow

    image = Pillow.open(io.BytesIO(data))
    return shots.Shot(
        width=image.width,
        path="",
        height=image.height,
        overflow=0,
        wrapped_buttons=(),
        gaps=(),
        stretched=("a photograph of a sent email: nothing in it was measured",),
    )


async def score(
    settings: Settings,
    tenant: uuid.UUID,
    name: str,
    images: list[bytes],
    taken: list[shots.Shot],
) -> dict[str, Any]:
    """Put one email through the production rubric, unchanged."""
    with tenant_session(settings, tenant) as session:
        scores, findings, _ = await review.critique(
            settings, session, tenant, shots=taken, images=images, brand="", brief=""
        )
        session.rollback()
    judged = {key: value for key, value in scores.items() if key != "mobile"}
    return {
        "name": name,
        "total": sum(scores.values()),
        "without_mobile": sum(judged.values()),
        "scores": scores,
        "findings": [f"{finding.criterion}: {finding.note[:140]}" for finding in findings],
    }


async def main() -> None:
    settings = Settings()
    reason = shots.available(settings)
    if reason:
        print(f"cannot photograph the known-bad email: {reason}")
        return

    with get_sessionmaker(settings)() as session:
        tenant = session.execute(text("select id from tenants limit 1")).scalar()

    OUT.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []

    for slug, data in golden_images(settings):
        found = await score(settings, tenant, slug, [data], [as_shot(data)])
        found["kind"] = "golden"
        results.append(found)
        print(f"golden   {slug:32} {found['without_mobile']:2}/14")

    if KNOWN_BAD.exists():
        where = Path(tempfile.mkdtemp(prefix="sendox-calibration-"))
        html = await asyncio.to_thread(KNOWN_BAD.read_text, encoding="utf-8")
        taken = await asyncio.to_thread(shots.take, settings, html, where)
        # The desktop photograph only, so both sides are judged on the same
        # evidence: a critic given two views of one email and one of another
        # is not comparing them.
        desktop = [shot for shot in taken if shot.width >= 600][:1]
        data = await asyncio.to_thread(Path(desktop[0].path).read_bytes)
        found = await score(settings, tenant, "bosant-laken-early", [data], [as_shot(data)])
        found["kind"] = "known bad"
        results.append(found)
        print(f"bad      {'bosant-laken-early':32} {found['without_mobile']:2}/14")

    golden = [row["without_mobile"] for row in results if row["kind"] == "golden"]
    bad = [row["without_mobile"] for row in results if row["kind"] == "known bad"]
    if golden and bad:
        gap = min(golden) - max(bad)
        print(f"\nworst golden {min(golden)}/14, best bad {max(bad)}/14, gap {gap}")
        print(
            f"the critic separates them by {gap}"
            if gap >= MEANINGFUL
            else "THE CRITIC DOES NOT SEPARATE THEM — do not trust the runs"
        )

    await asyncio.to_thread(
        (OUT / "calibration.json").write_text,
        json.dumps(results, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"written to {OUT / 'calibration.json'}")


if __name__ == "__main__":
    asyncio.run(main())
