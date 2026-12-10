"""Run the design pipeline across every evaluation brand and brief type.

    uv run python scripts/design_eval.py plan      # what it would run, free
    uv run python scripts/design_eval.py run       # generate, validate, review
    uv run python scripts/design_eval.py report    # read what the runs produced

Why this exists: every claim the project makes about the design agent — that
it composes rather than fills a template, that it is right about money, that
looking at its own work makes it better — is a claim about *brands*, plural.
One brand's email proves the pipeline runs. Seven brands across four brief
types is the smallest set where "it works" and "it works for Bosant" come
apart.

**The briefs are not written per brand.** Each type is an intent with a slot
filled from that brand's own catalogue at run time: its reduced products, its
newest, its busiest collection, what it says it sells. A brief written out per
shop would be the evaluation quietly telling each agent what to say.

**Nothing here scores anything.** The rubric lives in `design/review.py` and
runs in production on every build; this only asks for the emails and reads
back what production recorded. An evaluation with its own private scoring
would be measuring a system nobody uses.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, text

from sendox_api.clients import claude
from sendox_api.config import Settings
from sendox_api.db import get_sessionmaker, global_session, tenant_session
from sendox_api.models import (
    Collection,
    EmailRender,
    EmailReview,
    Message,
    Product,
    Validation,
)
from sendox_api.services import (
    brand_profile,
    copywriter,
    designer,
    offer,
    templates,
    validation,
)

# The same limit the build task gives its checks.
from sendox_api.tasks import VALIDATION_SECONDS

ROOT = Path(__file__).resolve().parent.parent
SET = Path(__file__).resolve().parent / "design_eval.json"
OUT = ROOT / "var" / "design-eval"

# The criteria a browser measures, and the only ones calibration showed the
# critic to be reliable on: shown emails these brands sent against a broken
# render of our own, it scored the sent ones 6/6 here every time and the
# broken one 4 or 5, while the totals out of 14 overlapped. So the totals are
# reported because the pass bar is written in them, and this is reported
# beside them because it is the number that means something.
STRUCTURAL = ("spacing", "hero", "images")

# What one email costs end to end — copy, design, checks, review and a
# redesign in about half of them — measured over the runs of 9 December:
# forty dollars across fifty-five emails. Rounded up.
DOLLARS_PER_EMAIL = 0.80
ASK_ABOVE_DOLLARS = 5.0
BATCH_TOGETHER = 6


def structural(run: Run) -> int:
    return sum(run.scores.get(name, 0) for name in STRUCTURAL)


def spec() -> dict[str, Any]:
    return json.loads(SET.read_text(encoding="utf-8"))


@dataclass
class Run:
    """One brand, one brief type, and what came of it."""

    brand: str
    tenant: str
    brief_type: str
    brief: str
    message_id: str = ""
    render_id: str = ""
    seconds: float = 0.0
    error: str = ""
    # Filled by `report`, from what production recorded.
    scores: dict[str, int] = field(default_factory=dict)
    total: int = 0
    rounds: int = 0
    passed: bool = False
    blockers: list[str] = field(default_factory=list)
    verdict: str = ""
    references: int = 0
    shots: list[str] = field(default_factory=list)
    # Filled by `pairwise`: better, equal or worse than the library email this
    # one most resembles, and what decided it.
    pairwise: str = ""
    pairwise_against: str = ""
    pairwise_why: str = ""
    # How the offer question was answered for this run, if it was asked.
    # The script has no merchant to ask, so it takes the second honest
    # answer — write the sale email, name no figure — and records that it
    # did, because the brief it wrote from is then not the brief here.
    offer_answer: str = ""
    # Claims the checker put to the merchant as "please confirm": not known
    # to be wrong, not sourced to anybody. Counted apart from blockers,
    # because the first is a question and the second is a refusal.
    confirms: list[str] = field(default_factory=list)
    # What the model calls for this one email cost, counted as they were
    # made. `replayed` calls were answered from kept replies and cost nothing.
    dollars: float = 0.0
    calls: int = 0
    replayed: int = 0
    cache_read_tokens: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "brand": self.brand,
            "tenant": self.tenant,
            "brief_type": self.brief_type,
            "brief": self.brief,
            "message_id": self.message_id,
            "render_id": self.render_id,
            "seconds": round(self.seconds, 1),
            "error": self.error,
            "scores": self.scores,
            "total": self.total,
            "rounds": self.rounds,
            "passed": self.passed,
            "blockers": self.blockers,
            "verdict": self.verdict,
            "references": self.references,
            "shots": self.shots,
            # Written out explicitly like everything else here, and this is
            # the cost of that: these three were added to the dataclass and
            # not to this method, so eleven comparisons were made, printed,
            # and dropped by the next `save`.
            "pairwise": self.pairwise,
            "pairwise_against": self.pairwise_against,
            "pairwise_why": self.pairwise_why,
            "offer_answer": self.offer_answer,
            "confirms": self.confirms,
            "dollars": round(self.dollars, 4),
            "calls": self.calls,
            "replayed": self.replayed,
            "cache_read_tokens": self.cache_read_tokens,
        }


def brands(settings: Settings) -> list[tuple[str, uuid.UUID]]:
    """The workspaces the evaluation set names, in the order it names them.

    Chosen by the shop they were built from, not by "every workspace with
    products": a database holds duplicates, half-built attempts and whatever
    the test suite left behind, and an evaluation that sweeps all of them is
    measuring the database rather than the pipeline.

    A named shop with no workspace, or a workspace with no catalogue, is
    reported and skipped — "seven brands" has to mean seven.
    """
    wanted = spec()["brands"]
    with get_sessionmaker(settings)() as session:
        rows = session.execute(text("select id, name, source_url from tenants")).all()

    def host_of(url: str | None) -> str:
        from urllib.parse import urlparse

        return (urlparse(url or "").netloc or "").lower().removeprefix("www.")

    found: list[tuple[str, uuid.UUID]] = []
    for shop in wanted["shops"]:
        matches = [row for row in rows if host_of(row.source_url) == shop]
        if not matches:
            print(f"  (no workspace built from {shop})")
            continue
        # The best-stocked, where a shop was tried more than once.
        best, size = None, -1
        for row in matches:
            with tenant_session(settings, row.id) as session:
                count = int(session.scalar(select(func.count()).select_from(Product)) or 0)
            if count > size:
                best, size = row, count
        if best is None or size == 0:
            print(f"  ({shop} has no catalogue yet)")
            continue
        found.append((best.name, best.id))

    for name in wanted.get("also", []):
        for row in rows:
            if row.name == name:
                found.append((row.name, row.id))
                break

    return found


def fill(settings: Settings, tenant: uuid.UUID, needs: str) -> str:
    """The slot a brief type asks for, from this brand's own data."""
    with tenant_session(settings, tenant) as session:
        if needs == "reduced_or_popular":
            # The *family* before the row: "the sale on Cure bambus sovemaske"
            # is a brief a merchant would write, and "the sale on Cure bambus
            # sovemaske - isblå" is a brief about one colourway of it.
            reduced = session.scalars(
                select(Product).where(Product.on_sale.is_(True)).order_by(Product.title)
            ).first()
            chosen = reduced or session.scalars(select(Product).order_by(Product.title)).first()
            if chosen is None:
                return ""
            return str(chosen.family_key or chosen.product_type or chosen.title)

        if needs == "newest":
            newest = session.scalars(select(Product).order_by(Product.created_at.desc())).first()
            return str(newest.title) if newest else ""

        if needs == "what_you_sell":
            profile = brand_profile.get_profile(session, tenant)
            said = (profile.what_you_sell if profile else "") or ""
            if said.strip():
                return said.strip()[:120]
            kinds = [
                row
                for (row,) in session.execute(
                    select(Product.product_type).where(Product.product_type.is_not(None))
                )
                if row
            ]
            return kinds[0] if kinds else "what we make"

        if needs == "collection":
            # Not the catch-all. Every Shopify shop has an "all products"
            # collection, and "an email for all our Alle produkter" is a brief
            # about nothing — it names the whole shop, so the call to action
            # it tests is the same as the home page.
            size = int(session.scalar(select(func.count()).select_from(Product)) or 0)
            groups = list(
                session.scalars(select(Collection).order_by(Collection.product_count.desc()))
            )
            for group in groups:
                holds = int(group.product_count or 0)
                if holds >= 2 and (not size or holds < size * 2):
                    return str(group.title)
            return str(groups[0].title) if groups else ""

    return ""


def briefs(settings: Settings, tenant: uuid.UUID) -> list[tuple[str, str]]:
    """This brand's four briefs, in its own words where it has any."""
    out: list[tuple[str, str]] = []
    for kind in spec()["brief_types"]:
        slot = fill(settings, tenant, kind["needs"])
        if not slot:
            continue
        out.append((kind["id"], kind["intent"].format(**{kind["needs"]: slot})))
    return out


async def generate(
    settings: Settings, brand: str, tenant: uuid.UUID, run: Run, *, review_here: bool = False
) -> None:
    """Write it, build it, and let production review it on its own queue."""
    started = time.monotonic()
    with claude.ledger() as book:
        await _generate(settings, tenant, run, review_here=review_here)
    run.dollars, run.calls = book.dollars, len(book.calls)
    run.replayed, run.cache_read_tokens = book.replayed, book.cache_read_tokens
    run.seconds = time.monotonic() - started


async def _generate(
    settings: Settings, tenant: uuid.UUID, run: Run, *, review_here: bool = False
) -> None:
    try:
        with tenant_session(settings, tenant) as session:
            brief_text = run.brief
            asked = offer.question_for(
                session, run.brief, brand_profile.resolve_locale(session, tenant)
            )
            if asked is not None:
                # No merchant on the end of a script. The other honest
                # answer is the one that can be given without inventing a
                # figure on a real brand's behalf.
                brief_text = offer.without_figures(run.brief)
                run.offer_answer = "without_figures"
            message = await copywriter.open_draft(
                settings, session, tenant, copywriter.Brief(goal=brief_text)
            )
            run.message_id = str(message.id)
            session.commit()

        with tenant_session(settings, tenant) as session:
            row = session.get(Message, uuid.UUID(run.message_id))
            render = await designer.render(settings, session, tenant, row)
            run.render_id = str(render.id)

            # The same checks the build task runs, with the same bound. The
            # evaluation has to exercise what production does, not a quieter
            # version of it — and validation lives in the task rather than in
            # the designer, so calling the designer alone would skip it.
            checked = await asyncio.wait_for(
                validation.validate(settings, session, tenant, row),
                # A batch answers in minutes, not seconds, and the bound is
                # there to catch something that has stopped answering.
                timeout=VALIDATION_SECONDS * (15 if settings.llm_batch else 1),
            )
            render.validation_id = checked.id
            session.commit()

        if review_here:
            # `designer.render` queues the visual review for a worker, and on
            # a laptop there is none: the scores every design claim rests on
            # would sit in Redis. Looked at here instead, by the same
            # function the worker calls.
            with tenant_session(settings, tenant) as session:
                await designer.review_render(settings, session, tenant, uuid.UUID(run.render_id))
                session.commit()
    except Exception as exc:  # noqa: BLE001 — one brand failing is a result
        run.error = f"{type(exc).__name__}: {exc}"[:300]


def collect(settings: Settings, run: Run) -> None:
    """Read back what production recorded for this run."""
    if not run.render_id:
        return
    with tenant_session(settings, uuid.UUID(run.tenant)) as session:
        render = session.get(EmailRender, uuid.UUID(run.render_id))
        if render is None:
            return
        run.references = len(render.inspirations or [])

        rounds = list(
            session.scalars(
                select(EmailReview)
                .where(EmailReview.render_id == render.id)
                .order_by(EmailReview.round)
            )
        )
        run.rounds = len(rounds)
        best = max(rounds, key=lambda row: row.total, default=None)
        if best is not None:
            run.scores = dict(best.scores or {})
            run.total = best.total
            run.passed = best.passed
            run.shots = [str(shot.get("url")) for shot in best.shots or [] if shot.get("url")]

        checked = session.get(Validation, render.validation_id) if render.validation_id else None
        if checked is not None:
            run.verdict = checked.verdict.value
            run.blockers = [
                str(finding.get("summary"))
                for finding in checked.findings
                if finding.get("severity") == "blocker"
            ]
            run.confirms = [
                f"{finding.get('kind') or 'claim'}: {finding.get('quote')}"
                for finding in checked.findings
                if finding.get("severity") == "confirm"
            ]


def plan(settings: Settings) -> list[Run]:
    runs: list[Run] = []
    for brand, tenant in brands(settings):
        for kind, brief in briefs(settings, tenant):
            runs.append(Run(brand=brand, tenant=str(tenant), brief_type=kind, brief=brief))
    return runs


def save(runs: list[Run], name: str = "runs.json") -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / name
    path.write_text(
        json.dumps([run.as_dict() for run in runs], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return path


def load(name: str = "runs.json") -> list[Run]:
    path = OUT / name
    if not path.exists():
        return []
    return [Run(**item) for item in json.loads(path.read_text(encoding="utf-8"))]


def not_clean(runs: list[Run]) -> list[Run]:
    """The runs that did not come through clean: blocked, or below the bar.

    Read off the stored results rather than re-derived, so "the nine" means
    the same nine the report meant.
    """
    bar = spec()["pass_bar"]["design_total"]
    return [
        run
        for run in runs
        if run.blockers
        or not run.total
        or run.total < bar
        or any(score == 0 for score in run.scores.values())
    ]


async def run_all(
    settings: Settings,
    limit: int | None = None,
    again: bool = False,
    *,
    out: str = "",
    review_here: bool = False,
    everything: bool = False,
    only: str = "",
    source: str = "runs.json",
    batch: bool = False,
    fresh: bool = False,
    ok: bool = False,
) -> None:
    # Kept replies on, always: an evaluation builds the same briefs again
    # and again, and a stage whose prompt has not changed since the last
    # run should not be paid for twice. `--fresh` is for measuring the
    # model's variance rather than a change.
    settings = settings.model_copy(update={"llm_cache": True, "llm_batch": batch})
    if again:
        # The same brands and the same briefs with their outcomes cleared:
        # a second measurement of the nine, not a new set.
        stored = load(source)
        runs = [
            Run(brand=run.brand, tenant=run.tenant, brief_type=run.brief_type, brief=run.brief)
            for run in (stored if everything else not_clean(stored))
        ]
        print(
            f"re-running {len(runs)} of {len(stored)}"
            + ("" if everything else " that were not clean")
        )
    else:
        runs = plan(settings)
    if only:
        # "bosant:sale,louvera:newsletter" — a brand's name, in part, and a
        # brief type. The runs a fix touches, and no others.
        wanted = [tuple(item.strip().lower().split(":")) for item in only.split(",") if item]
        runs = [
            run
            for run in runs
            if any(
                brand in run.brand.lower() and (not kind or kind[0] == run.brief_type)
                for brand, *kind in wanted
            )
        ]
    if limit:
        runs = runs[:limit]

    # The rule: anything expected to cost more than five dollars is stated
    # and waits for a yes. Kept replies make the real figure lower, never
    # higher, so this is the ceiling.
    expected = len(runs) * DOLLARS_PER_EMAIL * (0.5 if batch else 1.0)
    print(f"expected cost: up to ${expected:.2f} for {len(runs)} emails")
    if expected > ASK_ABOVE_DOLLARS and not ok:
        print(f"over ${ASK_ABOVE_DOLLARS:.0f}: not started. Run again with --ok once approved.")
        return
    # Beside the first measurement, never over it: the comparison is the
    # whole point of running them again.
    name = out or ("runs-offers.json" if again else "runs.json")
    if review_here:
        # Reviewed in this process below, so not also queued for a worker
        # that would look at the same email a second time whenever it starts.
        designer._queue_review = lambda *_, **__: None  # type: ignore[assignment]
    print(f"{len(runs)} runs across {len({run.brand for run in runs})} brands")

    async def one(index: int, run: Run) -> None:
        print(f"[{index}/{len(runs)}] {run.brand} · {run.brief_type}: {run.brief[:60]}")
        with claude.fresh() if fresh else contextlib.nullcontext():
            await generate(settings, run.brand, uuid.UUID(run.tenant), run, review_here=review_here)
        print(
            f"      {run.brand} · {run.brief_type}: "
            f"{'failed: ' + run.error if run.error else 'built ' + run.render_id[:8]} "
            f"in {run.seconds:.0f}s, ${run.dollars:.2f} "
            f"({run.calls} calls, {run.replayed} replayed)"
        )
        save(runs, name)

    if batch:
        # Side by side. A batch answers in minutes, and eleven emails each
        # waiting their turn behind fifteen of those is a day; together it
        # is about as long as the slowest one.
        gate = asyncio.Semaphore(BATCH_TOGETHER)

        async def gated(index: int, run: Run) -> None:
            async with gate:
                await one(index, run)

        await asyncio.gather(*(gated(i, run) for i, run in enumerate(runs, start=1)))
    else:
        for index, run in enumerate(runs, start=1):
            await one(index, run)
    print(f"\ncost: ${sum(run.dollars for run in runs):.2f} for {len(runs)} emails")
    print(f"written to {save(runs, name)}")


def _blocks_of(render: Any) -> list[str]:
    """The block sequence of what was actually rendered."""
    spec = render.spec or {}
    return [str(section.get("block")) for section in spec.get("sections") or []]


async def pairwise(settings: Settings) -> None:
    """Put every run beside the library email it most resembles.

    The rubric scores against a description of good. This scores against an
    email somebody shipped, which is the comparison the project's claim is
    actually about — and the one the rubric's total was shown not to make.

    The reference is chosen by structural similarity over the specs in
    `design/references.py`, the same measure the anti-copy check uses, and
    only references whose screenshot this machine can find are eligible: a
    comparison needs both pictures.
    """
    from sendox_api.design import inspiration, references, review, shots
    from sendox_api.design import plan as plan_rules

    runs = load()
    if not runs:
        print("nothing to compare; run it first")
        return

    reason = shots.available(settings)
    if reason:
        print(f"cannot photograph our own emails: {reason}")
        return

    library_dirs = [Path(settings.library_dir), ROOT / settings.library_seed_dir]
    with global_session(settings) as session:
        rows = {row.slug: row.image_url for row in templates.catalogue(session)}

    goldens: list[tuple[str, list[str], Any]] = []
    for slug, spec in references.REFERENCES.items():
        picture = inspiration._thumbnail(rows.get(slug), library_dirs)
        if picture is None:
            print(f"  ({slug}: no screenshot on this machine, so it cannot be compared against)")
            continue
        goldens.append((slug, [section.block for section in spec.sections], picture))
    if not goldens:
        print("no reference has a screenshot here")
        return

    for run in runs:
        if not run.render_id or run.pairwise:
            continue
        with tenant_session(settings, uuid.UUID(run.tenant)) as session:
            render = session.get(EmailRender, uuid.UUID(run.render_id))
            html, mine = (render.html, _blocks_of(render)) if render else ("", [])
        if not html or not mine:
            continue

        slug, _, picture = max(goldens, key=lambda item: plan_rules.similarity(mine, item[1]))
        taken = await asyncio.to_thread(
            shots.take, settings, html, OUT / f"pairwise-{run.render_id[:8]}"
        )
        desktop = next((shot for shot in taken if shot.width >= 600), None)
        if desktop is None:
            continue
        # Off the loop: a few megabytes from disk inside an async function is
        # exactly what ASYNC240 is about, and the loop is holding a browser
        # and two model calls open behind it.
        ours = await asyncio.to_thread(Path(desktop.path).read_bytes)

        try:
            with tenant_session(settings, uuid.UUID(run.tenant)) as session:
                verdict, why, _ = await review.compare(
                    settings,
                    session,
                    uuid.UUID(run.tenant),
                    ours=ours,
                    golden=picture,
                    golden_name=slug,
                    brand=run.brand,
                )
                session.commit()
        except (ValueError, RuntimeError) as exc:
            print(f"  {run.brand} · {run.brief_type}: not compared — {str(exc)[:90]}")
            continue

        run.pairwise, run.pairwise_against, run.pairwise_why = verdict, slug, why
        print(f"  {run.brand[:18]:18} {run.brief_type:11} {verdict:6} than {slug}")
        print(f"      {why[:140]}")
        save(runs)
    print(f"\nwritten to {save(runs)}")


def pictures_of(settings: Settings, run: Run) -> list[str]:
    """Where this run's photographs actually are.

    A review stores a URL built from `tracking_origin`, which on a laptop with
    no asset bucket names a host that has never had the file. So the on-disk
    location is preferred where the review recorded one, and the URL is only
    quoted when something else is serving it.
    """
    found: list[str] = []
    if not run.render_id:
        return found
    with tenant_session(settings, uuid.UUID(run.tenant)) as session:
        rounds = list(
            session.scalars(
                select(EmailReview).where(EmailReview.render_id == uuid.UUID(run.render_id))
            )
        )
    best = max(rounds, key=lambda row: row.total, default=None)
    for shot in (best.shots if best else None) or []:
        where = shot.get("file") or ""
        if where and Path(where).is_file():
            found.append(f"{shot.get('width')}px  {where}")
    if found:
        return found

    # Nothing readable here. Rather than print a URL that may or may not
    # resolve on this machine, photograph the render again: it is the HTML the
    # best round scored, the browser is already a dependency, and it costs
    # nothing. Runs reviewed before the shots were stored by key land here.
    from sendox_api.design import shots

    if shots.available(settings):
        return [f"not on this machine: {shot.get('url')}" for shot in (best.shots if best else [])]
    with tenant_session(settings, uuid.UUID(run.tenant)) as session:
        render = session.get(EmailRender, uuid.UUID(run.render_id))
        html = render.html if render else ""
    if not html:
        return found
    where = OUT / "worst" / f"{run.brand.split()[0].lower()}-{run.brief_type}"
    for shot in shots.take(settings, html, where):
        found.append(f"{shot.width}px  {shot.path}")
    return found


def report(settings: Settings, name: str = "runs.json") -> None:
    runs = load(name)
    if not runs:
        print("nothing to report; run it first")
        return
    for run in runs:
        collect(settings, run)
    save(runs, name)

    bar = spec()["pass_bar"]
    print(
        f"\n{'brand':22} {'brief':11} {'design':>7} {'measured':>9} "
        f"{'rounds':>6} {'refs':>5}  verdict"
    )
    for run in runs:
        print(
            f"{run.brand[:22]:22} {run.brief_type:11} "
            f"{(str(run.total) + '/16') if run.total else '—':>7} "
            f"{(str(structural(run)) + '/6') if run.total else '—':>9} "
            f"{run.rounds:>6} {run.references:>5}  {run.verdict or '—'}"
            + ("  BLOCKED" if run.blockers else "")
            + (f"  [{run.error[:40]}]" if run.error else "")
        )

    spent = [run for run in runs if run.calls]
    if spent:
        print("\ncost per email:")
        for run in spent:
            print(
                f"  {run.brand[:22]:22} {run.brief_type:11} ${run.dollars:5.2f}  "
                f"{run.calls} calls, {run.replayed} replayed, "
                f"{run.cache_read_tokens} tokens read from cache"
            )
        print(f"  total ${sum(run.dollars for run in spent):.2f}")

    scored = [run for run in runs if run.total]
    if scored:
        print(f"\npass bar: design ≥ {bar['design_total']}/16, no zeros, no blockers")
        passing = [
            run
            for run in scored
            if run.total >= bar["design_total"]
            and not any(score == 0 for score in run.scores.values())
            and not run.blockers
        ]
        print(f"met by {len(passing)} of {len(scored)} scored runs")

        print("\nby brand")
        for brand in sorted({run.brand for run in scored}):
            mine = [run for run in scored if run.brand == brand]
            print(
                f"  {brand[:22]:22} mean {sum(r.total for r in mine) / len(mine):4.1f}/16 "
                f"· measured {sum(structural(r) for r in mine) / len(mine):4.1f}/6 "
                f"over {len(mine)}"
            )
        print("\nby brief type")
        for kind in sorted({run.brief_type for run in scored}):
            mine = [run for run in scored if run.brief_type == kind]
            print(
                f"  {kind:12} mean {sum(r.total for r in mine) / len(mine):4.1f}/16 "
                f"· measured {sum(structural(r) for r in mine) / len(mine):4.1f}/6 "
                f"over {len(mine)}"
            )

        print("\nwhere the rubric says no")
        tally: dict[str, int] = {}
        for run in scored:
            for name, score in run.scores.items():
                if score < 2:
                    tally[name] = tally.get(name, 0) + 1
        for name, count in sorted(tally.items(), key=lambda item: -item[1]):
            print(f"  {name:12} below 2 in {count} of {len(scored)}")

        compared = [run for run in scored if run.pairwise]
        if compared:
            print("\nbeside the library email each one most resembles")
            tally: dict[str, int] = {}
            for run in compared:
                tally[run.pairwise] = tally.get(run.pairwise, 0) + 1
            for verdict in ("better", "equal", "worse"):
                if verdict in tally:
                    print(f"  {verdict:7} {tally[verdict]} of {len(compared)}")
            for run in compared:
                print(
                    f"  {run.brand[:18]:18} {run.brief_type:11} {run.pairwise:6} "
                    f"than {run.pairwise_against}"
                )

        print("\nwhat the checks blocked")
        reasons: dict[str, int] = {}
        for run in scored:
            for blocker in run.blockers:
                key = blocker.split(":")[0][:60]
                reasons[key] = reasons.get(key, 0) + 1
        if reasons:
            for reason, count in sorted(reasons.items(), key=lambda item: -item[1]):
                print(f"  {count}x  {reason}")
        else:
            print("  nothing")

        print("\nworst three, by what is measured")
        for run in sorted(scored, key=lambda r: (structural(r), r.total))[:3]:
            print(
                f"  {run.brand} · {run.brief_type}: measured {structural(run)}/6, "
                f"total {run.total}/16"
            )
            for name in pictures_of(settings, run):
                print(f"      {name}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["plan", "run", "report", "pairwise"])
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument(
        "--again",
        action="store_true",
        help="re-run only the runs that were not clean, into runs-offers.json",
    )
    parser.add_argument(
        "--name",
        default="runs.json",
        help="which results file to read for report and pairwise",
    )
    parser.add_argument(
        "--everything",
        action="store_true",
        help="with --again: every stored run, the same brands and briefs, not only the unclean",
    )
    parser.add_argument("--out", default="", help="results file to write for run")
    parser.add_argument(
        "--only", default="", help='with run: "brand:type,brand:type" — just these runs'
    )
    parser.add_argument("--batch", action="store_true", help="half price, minutes per call")
    parser.add_argument("--fresh", action="store_true", help="ignore kept replies")
    parser.add_argument("--ok", action="store_true", help="the cost was approved")
    parser.add_argument(
        "--review-here",
        action="store_true",
        help="run the visual review in this process instead of queueing it",
    )
    args = parser.parse_args()

    settings = Settings()
    if args.action == "plan":
        for run in plan(settings):
            print(f"{run.brand[:22]:22} {run.brief_type:11} {run.brief}")
    elif args.action == "run":
        asyncio.run(
            run_all(
                settings,
                args.limit,
                again=args.again,
                out=args.out,
                review_here=args.review_here,
                everything=args.everything,
                only=args.only,
                source=args.name,
                batch=args.batch,
                fresh=args.fresh,
                ok=args.ok,
            )
        )
    elif args.action == "pairwise":
        asyncio.run(pairwise(settings))
    else:
        report(settings, args.name)


if __name__ == "__main__":
    main()
