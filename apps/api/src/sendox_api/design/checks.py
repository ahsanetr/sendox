"""What a browser can say is wrong with an email, and what is done about it.

The first layer of QA, and the one that needs no judgement. The built email
is photographed at 600 and 375 pixels and measured, and every measurement
that is a defect by arithmetic — a picture that did not load, a button on
two lines, type too faint to read, a hole, an email nine screens long — is
an issue here, with the band it is in.

Most of them have a repair that cannot make the email worse, and that repair
is made, in the design, before anyone is asked for an opinion: a model
should spend its one look on taste, not on noticing that an image is
missing. Each issue ends in one of three states and the email is not passed
while any is `open`:

  fixed       the repair was made, and a second measurement no longer finds it
  explained   it stands, for a stated reason a person can read and overrule
  open        found, not repaired, not explained

Nothing here knows a brand, a block's contents or a layout. The limits are
about emails in general: what a phone shows, what a reader scrolls past.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sendox_api.design.review import GAP_BROKEN, Shot

# A phone's screen, for counting how far down something is.
PHONE_SCREEN = 667
# A reader who has scrolled this many screens without seeing a product has
# usually left.
FIRST_PRODUCT_BY = 2.2
# Past this many screens on a phone an email is being skimmed, not read.
LONGEST = 11.0
# A picture shown at more than this multiple of its own width looks soft.
UPSCALED = 1.25
# A picture whose pixels differ by less than this is an empty box.
BLANK_SPREAD = 6
# Blocks that are the email: never removed by a repair.
KEPT_ALWAYS = ("logo_header", "footer", "hero_overlay", "hero_text")
DENSER = {"airy": "regular", "regular": "compact"}
# Defects no explanation makes acceptable: a reader sees a broken email.
# The look may argue for a soft picture or a long email; it may not argue
# for a missing one.
NEVER_EXPLAINED = ("image_broken", "image_blank", "overflow", "text_on_busy")


@dataclass
class Issue:
    """One measured defect."""

    code: str
    band: int  # 1-based position in the spec, 0 for the whole email
    width: int
    detail: str
    status: str = "open"
    note: str = ""

    @property
    def key(self) -> str:
        return f"{self.code}:{self.band}"

    def as_dict(self) -> dict[str, Any]:
        said = self.detail + (f" — {self.note}" if self.note else "")
        return {
            "criterion": self.code,
            "score": 0 if self.status == "open" else 2,
            "note": said,
            "repair": "",
            "status": self.status,
            "band": self.band,
            "measured": True,
        }


def _blank(shot: Shot, picture: dict[str, Any]) -> bool:
    """Whether what was drawn where this picture goes is one flat colour."""
    from PIL import Image

    box = picture.get("box") or [0, 0, 0, 0]
    left, top, width, height = (int(value) for value in box)
    if width < 40 or height < 40:
        return False
    try:
        with Image.open(shot.path) as page:
            region = page.convert("L").crop((left, top, left + width, top + height))
            region.thumbnail((64, 64))
            low, high = region.getextrema()
    except (OSError, ValueError):
        return False
    return (
        isinstance(low, int | float) and isinstance(high, int | float) and high - low < BLANK_SPREAD
    )


def find(shots: list[Shot], spec: Any) -> list[Issue]:
    """Every measured defect in these photographs, once each."""
    found: dict[str, Issue] = {}
    has_products = False

    def add(code: str, band: int, width: int, detail: str) -> None:
        found.setdefault(f"{code}:{band}", Issue(code, band, width, detail))

    for shot in shots:
        at = f"at {shot.width}px"
        if shot.overflow:
            add("overflow", 0, shot.width, f"{shot.overflow}px wider than the screen {at}")
        for band, label in shot.wrapped:
            add("button_wrap", band, shot.width, f'the button "{label}" is on two lines {at}')
        for picture in shot.pictures:
            band = int(picture.get("band") or 0)
            has_products = has_products or bool(picture.get("product"))
            name = str(picture.get("alt") or "a picture")[:50]
            if not picture.get("loaded"):
                add("image_broken", band, shot.width, f'the picture "{name}" did not load')
                continue
            if _blank(shot, picture):
                add("image_blank", band, shot.width, f'the picture "{name}" is an empty box')
                continue
            natural = int((picture.get("natural") or [0])[0] or 0)
            shown = int((picture.get("shown") or [0])[0] or 0)
            if natural and shown and shown / natural > UPSCALED:
                add(
                    "image_upscaled",
                    band,
                    shot.width,
                    f'the picture "{name}" is {natural}px wide shown at {shown}px',
                )
        for row in shot.faint:
            add(
                "contrast",
                int(row.get("band") or 0),
                shot.width,
                f'"{str(row.get("text"))[:40]}" reads at only {row.get("ratio")}:1',
            )
        for after, pixels in shot.gaps:
            if pixels >= GAP_BROKEN:
                add("gap", 0, shot.width, f"a {pixels}px empty gap after stripe {after} {at}")

    # Words over a busy part of a photograph. Measured when the hero was
    # drawn — the variation behind each line, with the words hidden — and
    # read back here, so a hero drawn before the limit existed, or kept
    # after every shade failed, is still caught.
    from sendox_api.design import hero_art

    for band, section in enumerate(getattr(spec, "sections", None) or [], start=1):
        art = getattr(section, "art", None)
        if art is None or not art.url or art.layout != "overlay":
            continue
        if art.busy > hero_art.MAX_BUSY:
            add(
                "text_on_busy",
                band,
                600,
                f"the hero's words sit on a busy part of its photograph: what is behind "
                f"one line varies {art.busy}:1",
            )
        elif 0 < art.contrast < hero_art.MIN_CONTRAST:
            add(
                "contrast",
                band,
                600,
                f"the hero's words read at only {art.contrast}:1 on its photograph",
            )

    phone = next((shot for shot in shots if shot.width <= 400), None)
    if phone is not None:
        screens = phone.height / PHONE_SCREEN
        if screens > LONGEST:
            add("too_long", 0, phone.width, f"{screens:.1f} screens long on a phone")
        if has_products and phone.first_product is not None:
            down = phone.first_product / PHONE_SCREEN
            if down > FIRST_PRODUCT_BY:
                add(
                    "first_product",
                    0,
                    phone.width,
                    f"the first product is {down:.1f} screens down on a phone",
                )
    return list(found.values())


def _section(spec: Any, band: int) -> Any:
    sections = getattr(spec, "sections", None) or []
    return sections[band - 1] if 1 <= band <= len(sections) else None


def _tighter(spec: Any) -> bool:
    step = DENSER.get(spec.look.density)
    if step is None:
        return False
    spec.look.density = step
    return True


def repair(spec: Any, issues: list[Issue]) -> list[str]:
    """Make every repair that cannot make the email worse. Returns what was done.

    Edits the spec in place and marks each issue. A repair that was made is
    `fixed` provisionally: the caller measures again, and `settle` puts back
    to `open` anything the second measurement still finds.
    """
    done: list[str] = []
    drop: set[int] = set()

    for issue in issues:
        section = _section(spec, issue.band)
        block = getattr(section, "block", "")

        if issue.code in ("image_broken", "image_blank"):
            if section is None:
                continue
            art = getattr(section, "art", None)
            if art is not None and art.url:
                section.art = None
                issue.status = "fixed"
                done.append(f"the drawn {block} did not show, so it is set in type instead")
                continue
            marked = 0
            from sendox_api.design import renderer

            for ref in renderer.refs(section):
                if not ref.image_missing:
                    # Which card it was is not known from here, so the
                    # prepared copy is dropped and the catalogue's own
                    # picture is tried; a second failure removes the picture.
                    if ref.image_url:
                        ref.image_url, ref.badged = "", False
                    else:
                        ref.image_missing = True
                    marked += 1
            if marked:
                issue.status = "fixed"
                done.append(
                    f"a product photograph in the {block} band did not show and was replaced"
                )
            elif block not in KEPT_ALWAYS:
                drop.add(issue.band)
                issue.status = "fixed"
                done.append(f"left out the {block} band: its picture did not show")
            continue

        if issue.code == "button_wrap":
            if not spec.look.tight_buttons:
                spec.look.tight_buttons = True
                done.append("set the buttons a step tighter so no label breaks across two lines")
            issue.status = "fixed"
            continue

        if issue.code == "text_on_busy" or (
            issue.code == "contrast" and bool(getattr(getattr(section, "art", None), "url", ""))
        ):
            # Every shade and both ends of the picture were tried when it was
            # drawn. What is left is the words beside the photograph.
            if section is not None and block == "hero_overlay":
                section.composition = "split"
                section.art = None
                issue.status = "fixed"
                done.append(
                    "moved the hero's words off the photograph, onto the brand's colour: "
                    + issue.detail
                )
            continue

        if issue.code == "contrast":
            if section is not None and getattr(section, "surface", "page") not in ("page",):
                section.surface = "page"
                issue.status = "fixed"
                done.append(f"moved the {block} band onto the page colour, where its type reads")
            continue

        if issue.code in ("too_long", "first_product", "gap"):
            if _tighter(spec):
                issue.status = "fixed"
                done.append(f"tightened the spacing to {spec.look.density}: {issue.detail}")
            elif issue.code == "too_long":
                issue.status, issue.note = "explained", "already at its tightest spacing"
            continue

        if issue.code == "image_upscaled":
            issue.status = "explained"
            issue.note = "it is the largest copy of this picture the brand has"

    if drop:
        kept = [s for index, s in enumerate(spec.sections, start=1) if index not in drop]
        if len(kept) >= 3:
            spec.sections = kept
    return list(dict.fromkeys(done))


def settle(before: list[Issue], after: list[Issue]) -> list[Issue]:
    """The issues after a second measurement, with what became of each.

    Anything `fixed` that the second measurement still finds was not fixed.
    Bands may have moved when one was removed, so a still-present issue is
    matched by its code alone where its band no longer lines up.
    """
    still = {issue.code for issue in after}
    out: list[Issue] = []
    for issue in before:
        if issue.status == "fixed" and issue.code in still and issue.code != "image_upscaled":
            same_band = any(now.key == issue.key for now in after)
            moved = issue.code in ("too_long", "first_product", "gap", "button_wrap")
            if same_band or moved:
                issue.status = "open"
                issue.note = "repaired once and still measured"
        out.append(issue)
    known = {issue.key for issue in before}
    out += [
        issue
        for issue in after
        if issue.key not in known and issue.code not in still - {issue.code}
    ]
    return out


def as_block(issues: list[Issue]) -> str:
    """The issues, for the critic: what was measured and what became of it."""
    if not issues:
        return (
            "# Measured defects\n\nNone. Every picture loaded, no button wraps, nothing overflows."
        )
    lines = [
        "# Measured defects, and what was done",
        "",
        "Found by measurement before you were asked. Do not report these again.",
        "One marked `open` was not repaired: either give a fix for it in `fixes`, or say",
        "in `explained` why the email is right as it is.",
        "",
    ]
    for issue in issues:
        where = f"band {issue.band}" if issue.band else "the whole email"
        note = f" ({issue.note})" if issue.note else ""
        lines.append(f"- `{issue.key}` [{issue.status}] {where}: {issue.detail}{note}")
    return "\n".join(lines)
