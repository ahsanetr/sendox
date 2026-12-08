"""A scoring sheet for a person, and the agreement once they have filled it in.

    uv run python scripts/agreement_sheet.py sheet     # pick nine, export, make the sheet
    uv run python scripts/agreement_sheet.py agree     # compare their scores with the critic's

The critic's scores are the evidence for every claim about the design
pipeline, and it is a model grading a model. Calibration shows it can tell a
sent email from an early render; this asks the harder question — does it agree
with a person on the ordinary middle, where most emails live.

**The sheet carries no scores.** Nine emails across brands and brief types,
chosen to span what the critic thought of them — three it liked, three it was
unsure about, three it did not — but the sheet says only which email is which,
because a sheet that shows the critic's answer measures nothing but anchoring.

Agreement is reported two ways, because they answer different questions:
exact agreement per criterion (did we give the same 0, 1 or 2) and agreement
within one point (did we broadly see the same thing). A critic that is
systematically one point generous is useful and should be visible as that,
not hidden inside an average.
"""

from __future__ import annotations

import argparse
import json
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import select, text

from sendox_api.config import Settings
from sendox_api.db import get_sessionmaker, tenant_session
from sendox_api.design import review
from sendox_api.models import EmailRender, EmailReview, Message

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "var" / "agreement"
HOW_MANY = 9


def chosen(settings: Settings) -> list[dict[str, Any]]:
    """Nine reviewed emails, spanning what the critic made of them.

    Three from the top of its range, three from the middle, three from the
    bottom. Spread over brands and brief types where the scores allow it: a
    sheet of nine emails from one brand would measure agreement about one
    brand's photography.
    """
    scored: list[dict[str, Any]] = []
    with get_sessionmaker(settings)() as session:
        tenants = session.execute(text("select id, name from tenants")).all()

    for row in tenants:
        with tenant_session(settings, row.id) as session:
            for best in session.scalars(
                select(EmailReview).where(EmailReview.total > 0).order_by(EmailReview.created_at)
            ):
                render = session.get(EmailRender, best.render_id)
                message = session.get(Message, best.message_id) if render else None
                if render is None or not render.html or message is None:
                    continue
                scored.append(
                    {
                        "brand": row.name,
                        "tenant": str(row.id),
                        "render_id": str(best.render_id),
                        "round": best.round,
                        "brief": (message.goal or "")[:90],
                        "critic_total": best.total,
                        "critic_scores": dict(best.scores or {}),
                    }
                )

    if len(scored) <= HOW_MANY:
        return scored

    # Keep the best round per render, then take three from each third of the
    # critic's range, spreading over brands as far as the scores allow.
    by_render: dict[str, dict[str, Any]] = {}
    for item in scored:
        kept = by_render.get(item["render_id"])
        if kept is None or item["critic_total"] > kept["critic_total"]:
            by_render[item["render_id"]] = item
    ranked = sorted(by_render.values(), key=lambda item: -item["critic_total"])

    third = max(1, len(ranked) // 3)
    bands = (ranked[:third], ranked[third : third * 2], ranked[third * 2 :])
    picked: list[dict[str, Any]] = []
    for band in bands:
        seen: set[str] = set()
        for item in band:
            if len(picked) >= HOW_MANY:
                break
            # One per brand first, so nine emails are not one brand's nine.
            if item["brand"] in seen and len(band) > 3:
                continue
            seen.add(item["brand"])
            picked.append(item)
            if len([p for p in picked if p in band]) >= 3:
                break

    # Top up. The brand rule above can starve a band — with seven of fifteen
    # reviewed renders belonging to one brand, the first pass returned seven
    # emails rather than nine — and a short sheet measures agreement over
    # less. Filling from the rest keeps the three bands' shape and takes the
    # least-represented brand first, so the top-up widens the sheet instead
    # of handing the remaining places to whoever has the most.
    if len(picked) < HOW_MANY:
        chosen_ids = {item["render_id"] for item in picked}
        rest = [item for item in ranked if item["render_id"] not in chosen_ids]
        while rest and len(picked) < HOW_MANY:
            counts: dict[str, int] = {}
            for item in picked:
                counts[item["brand"]] = counts.get(item["brand"], 0) + 1
            rest.sort(key=lambda item: (counts.get(item["brand"], 0), -item["critic_total"]))
            picked.append(rest.pop(0))

    return picked[:HOW_MANY]


def photograph(settings: Settings, item: dict[str, Any], index: int) -> list[str]:
    """Photograph the email this review scored, at both widths.

    Taken here rather than downloaded from the review's stored shots, and the
    reason is worth writing down: a shot is stored through the asset store,
    which falls back to this machine's disk when no bucket is configured, and
    the URL it returns is built from `tracking_origin` — the host this process
    calls itself. On a laptop configured against the deployed API that URL
    names a file the deployed host has never had. A sheet of nine emails with
    no pictures in it is not a sheet.

    The render's own HTML is the one the best round scored (`review_render`
    keeps the best round's HTML on the row), so this reproduces what the
    critic saw rather than something near it, and it costs nothing.
    """
    from sendox_api.design import shots

    reason = shots.available(settings)
    if reason:
        print(f"  (email {index}: cannot photograph — {reason})")
        return []

    with tenant_session(settings, uuid.UUID(item["tenant"])) as session:
        render = session.get(EmailRender, uuid.UUID(item["render_id"]))
        html = render.html if render else ""
    if not html:
        print(f"  (email {index}: the render has no HTML)")
        return []

    taken = shots.take(settings, html, OUT / f"raw-{index}")
    files: list[str] = []
    for shot in taken:
        wide = "desktop" if shot.width >= 600 else "mobile"
        name = f"email-{index}-{wide}.png"
        (OUT / name).write_bytes(Path(shot.path).read_bytes())
        files.append(name)
    return files


def sheet(settings: Settings) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    picked = chosen(settings)
    if not picked:
        print("nothing has been reviewed yet")
        return

    saved: list[dict[str, Any]] = []
    for index, item in enumerate(picked, start=1):
        files = photograph(settings, item, index)
        saved.append({**item, "files": files, "label": f"email-{index}"})

    # The answer key, kept apart from the sheet so that opening one does not
    # show the other.
    (OUT / "key.json").write_text(json.dumps(saved, indent=2, ensure_ascii=False), encoding="utf-8")

    lines = [
        "# Scoring sheet",
        "",
        "Nine emails, each photographed at 600px and at 375px. Score each one",
        "0, 1 or 2 against the same rubric the system uses, writing the number",
        "beside the criterion. Nothing here says what the system thought.",
        "",
        "0 = wrong or broken · 1 = passable · 2 = a designer would ship it",
        "",
    ]
    for name, meaning in review.RUBRIC.items():
        lines.append(f"**{name}** — {meaning}")
    lines.append("")
    for index, item in enumerate(saved, start=1):
        lines += [
            f"## email-{index}",
            "",
            f"Files: {', '.join(item['files']) or '(no screenshot)'}",
            "",
            "| criterion | your score |",
            "|---|---|",
        ]
        lines += [f"| {name} | |" for name in review.RUBRIC]
        lines += ["", "Anything you want to say about it:", "", "> ", ""]

    (OUT / "sheet.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"{len(saved)} emails exported to {OUT}")
    print(f"  sheet:  {OUT / 'sheet.md'}")
    print(f"  key:    {OUT / 'key.json'} (do not open before scoring)")


def agree() -> None:
    """Compare a filled-in sheet with what the critic said.

    The sheet is read as `scores.json`: `{"email-1": {"hierarchy": 2, …}, …}`.
    Markdown tables are for people; a comparison needs the numbers.
    """
    key_path, mine_path = OUT / "key.json", OUT / "scores.json"
    if not key_path.exists() or not mine_path.exists():
        print(f"need both {key_path} and {mine_path}")
        return

    key = {item["label"]: item for item in json.loads(key_path.read_text(encoding="utf-8"))}
    mine = json.loads(mine_path.read_text(encoding="utf-8"))

    exact = within_one = compared = 0
    harsher = kinder = 0
    per_criterion: dict[str, list[int]] = {}

    for label, theirs in mine.items():
        critic = key.get(label, {}).get("critic_scores", {})
        for criterion, human in theirs.items():
            if criterion not in critic:
                continue
            gap = int(critic[criterion]) - int(human)
            compared += 1
            exact += 1 if gap == 0 else 0
            within_one += 1 if abs(gap) <= 1 else 0
            kinder += 1 if gap > 0 else 0
            harsher += 1 if gap < 0 else 0
            per_criterion.setdefault(criterion, []).append(gap)

    if not compared:
        print("no overlapping scores to compare")
        return

    print(f"compared {compared} scores across {len(mine)} emails")
    print(f"  exact agreement      {exact / compared:.0%}")
    print(f"  within one point     {within_one / compared:.0%}")
    print(f"  critic more generous {kinder / compared:.0%}")
    print(f"  critic harsher       {harsher / compared:.0%}")
    print("\nby criterion (mean gap, positive = critic scored it higher)")
    for criterion, gaps in sorted(per_criterion.items(), key=lambda kv: -abs(sum(kv[1]))):
        print(f"  {criterion:12} {sum(gaps) / len(gaps):+.2f} over {len(gaps)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["sheet", "agree"])
    args = parser.parse_args()
    if args.action == "sheet":
        sheet(Settings())
    else:
        agree()


if __name__ == "__main__":
    main()
