"""Photographing a rendered email, by driving a real browser.

The HTML is written to a temporary file and opened in headless Chromium at
600px and 375px, which are the widths every email client lays an email out at
and the width of a phone. A browser rather than anything cheaper because the
measurements that matter — what overflows, what wraps, where the gaps are —
are the result of layout, and layout is what a browser does.

**It may not be there.** The browser ships in one image — the QA worker's —
because the API, Beat and the general worker will never open one and three
idle copies of Chromium are paid for on every deploy. So this reports whether
it can run, and the caller records "not looked at, because there was no
browser" rather than treating an unphotographed email as one that passed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import structlog

from sendox_api.config import Settings
from sendox_api.design.review import Shot

log = structlog.get_logger(__name__)

# Both widths in one browser launch; the launch is most of the cost.
SCRIPT = "scripts/email-shots.mjs"

# A browser that has not answered in this long is a browser that is not going
# to. The whole point of the step is to be cheaper than a person looking.
TIMEOUT_SECONDS = 180

# How far a photograph may be scaled up before it stops being a photograph.
# Below this, what the reader sees is softer than what the brand supplied.
SHARP_ENOUGH = 0.8

# A full-width band taller than this much of its own width is a long scroll
# past one picture, however well the picture is cropped.
TALL_BAND = 1.25


def harness() -> Path:
    """The directory holding the screenshot script and its browser.

    `apps/api` in a checkout and `/app` in the image are the same path
    relative to this module — `parents[3]` either way — which is why the
    script lives in the API workspace rather than the web one. It used to
    live beside the web test suite, where the worker image cannot reach it:
    Docker cannot copy across build contexts, so the service that needed it
    in production could not have it.
    """
    return Path(__file__).resolve().parents[3]


def available(settings: Settings) -> str:
    """Why photography cannot run, or an empty string if it can.

    A reason rather than a boolean because the reason is what gets recorded
    on the review, and "no browser in this image" and "node is not
    installed" want different answers from whoever reads it.
    """
    root = harness()
    if not (root / SCRIPT).is_file():
        return f"the screenshot script is not in this image ({root / SCRIPT})"
    if shutil.which("node") is None:
        return "node is not on the path in this image"
    if not _playwright_in(root):
        return "playwright is not installed in this image"
    return ""


def _playwright_in(root: Path) -> Path | None:
    """Where `node` will find playwright from, if anywhere.

    Two layouts, deliberately: the worker image installs it beside the script
    in `scripts/node_modules`, and a developer's checkout already has it in
    the web workspace for the mobile check. Looking in both means neither has
    to install it twice.
    """
    for candidate in (root / "scripts", root.parent / "web"):
        if (candidate / "node_modules" / "playwright").is_dir():
            return candidate
    return None


def _stretched(images: list[dict[str, object]]) -> list[str]:
    """Photographs being shown larger than they are, in words.

    The hero of the first real generation was a 4000x5997 portrait shown as a
    556x834 band: not stretched at all, and the wrong shape entirely. Both are
    worth saying, and only a browser knows either.
    """
    notes: list[str] = []
    for image in images:
        natural = image.get("natural") or [0, 0]
        shown = image.get("shown") or [0, 0]
        if not isinstance(natural, list) or not isinstance(shown, list):
            continue
        alt = str(image.get("alt") or "a picture")[:40]
        if not image.get("loaded"):
            notes.append(f'the picture "{alt}" did not load at all')
            continue
        wide, high = int(natural[0] or 0), int(natural[1] or 0)
        box_wide, box_high = int(shown[0] or 0), int(shown[1] or 0)
        if not wide or not box_wide:
            continue
        if wide / box_wide < SHARP_ENOUGH:
            notes.append(
                f'the picture "{alt}" is {wide}px wide shown in {box_wide}px, so it is '
                "being stretched and will look soft"
            )
        elif high and box_high:
            supplied = high / wide
            displayed = box_high / box_wide
            if abs(supplied - displayed) > 0.25:
                notes.append(
                    f'the picture "{alt}" is {wide}x{high} shown as {box_wide}x{box_high} — '
                    "a different shape from the one supplied, so it is cropped hard"
                )
            elif displayed > TALL_BAND and box_wide >= 300:
                # Not stretched and not cropped — just the wrong shape for a
                # band. The first real generation put a 4000x5997 portrait
                # across its hero at its own ratio, which is 834px of one
                # photograph in a 2957px email, and every ratio check passed
                # it because nothing was distorted.
                notes.append(
                    f'the picture "{alt}" is shown {box_wide}x{box_high} — a band taller '
                    "than it is wide, which is a long way to scroll past one photograph"
                )
    return notes


def take(settings: Settings, html: str, into: Path) -> list[Shot]:
    """Photograph this email. Raises `RuntimeError` if it cannot.

    The caller decides what to do about that; this does not return an empty
    list, because "no photographs" and "photographs showing nothing wrong"
    must never be the same value.
    """
    reason = available(settings)
    if reason:
        raise RuntimeError(reason)

    root = harness()
    into.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as work:
        page = Path(work) / "email.html"
        page.write_text(html, encoding="utf-8")
        try:
            done = subprocess.run(
                ["node", str(root / SCRIPT), str(page), str(into)],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=TIMEOUT_SECONDS,
                check=False,
                # Where playwright is, because node resolves a bare import
                # from the script's own tree and the two layouts put it in
                # different places.
                env={**os.environ, "SENDOX_PLAYWRIGHT_DIR": str(_playwright_in(root) or root)},
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"the browser did not answer in {TIMEOUT_SECONDS}s") from exc

    if done.returncode != 0:
        raise RuntimeError(f"the browser failed: {(done.stderr or done.stdout)[:300]}")

    try:
        measured = json.loads(done.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"the browser's measurements could not be read: {exc}") from exc

    shots: list[Shot] = []
    for name in ("desktop", "mobile"):
        one = measured.get(name) or {}
        shots.append(
            Shot(
                width=int(one.get("width") or 0),
                path=str(into / f"{name}.png"),
                height=int(one.get("height") or 0),
                overflow=int(one.get("overflow") or 0),
                wrapped_buttons=tuple(
                    str(button.get("text") or "")
                    for button in one.get("buttons") or []
                    if int(button.get("lines") or 1) > 1
                ),
                gaps=tuple(
                    (int(gap.get("after") or 0), int(gap.get("pixels") or 0))
                    for gap in one.get("gaps") or []
                ),
                stretched=tuple(_stretched(one.get("images") or [])),
                sections=tuple(
                    (
                        int(row.get("band") or 0),
                        int(row.get("top") or 0),
                        int(row.get("height") or 0),
                    )
                    for row in one.get("sections") or []
                ),
                pictures=tuple(dict(image) for image in one.get("images") or []),
                wrapped=tuple(
                    (int(button.get("band") or 0), str(button.get("text") or ""))
                    for button in one.get("buttons") or []
                    if int(button.get("lines") or 1) > 1
                ),
                faint=tuple(dict(row) for row in one.get("faint") or []),
                first_product=(
                    int(one["firstProduct"]) if one.get("firstProduct") is not None else None
                ),
            )
        )
    log.info(
        "shots.taken",
        heights=[shot.height for shot in shots],
        overflow=[shot.overflow for shot in shots],
    )
    return shots
