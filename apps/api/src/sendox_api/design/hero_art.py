"""A hero composed as a designer would compose one, and delivered as a picture.

What a mail client can lay out is a table. A hero wants what a table cannot
do: a photograph bled to the edges with type set over a shade that fades
into it, an offer in a roundel overlapping the corner, the brand's own
display face at a size no fallback font will hold. So the hero is composed
where those things are possible — HTML and CSS in a real browser, from the
brand kit's fonts and colours and the brand's own photograph — photographed
at twice its size, and sent as one image.

Nothing here is a template in the sense of a fixed design: every colour,
face, size and radius is read from the kit, the words are the section's,
and the composition is the design's choice of three. What is fixed is the
checking. A picture of type cannot be reflowed by the reader's phone, so it
is measured before it is kept:

- **Contrast.** The hero is photographed a second time with its words
  hidden, and the contrast of every line against what is actually behind it
  is computed. Under the bar, the shade is strengthened and it is drawn
  again; if no shade is enough the words come off the photograph onto a
  band of the brand's colour.
- **A phone.** The picture is shown 375 pixels wide on a phone, five eighths
  of its drawn size. The smallest type in it is checked at that size, and
  the whole hero is drawn larger if it would be too small to read.
- **The photograph.** A hero whose photograph did not load is not kept.

The email still carries the words: they are the picture's alt text, in
reading order, and the picture is linked where its button goes.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import Any

import structlog

from sendox_api.config import Settings
from sendox_api.design import shots
from sendox_api.design.kit import BrandKit
from sendox_api.design.spec import HeroArt
from sendox_api.services.email_styling import contrast_ratio

log = structlog.get_logger(__name__)

SCRIPT = "scripts/hero-art.mjs"
TIMEOUT_SECONDS = 90

WIDTH = 600
# What a phone shows the picture at, as a share of how it was drawn.
ON_A_PHONE = 375 / WIDTH

# The bar for type over anything: WCAG's for ordinary text.
MIN_CONTRAST = 4.5
# The smallest type a phone may be asked to show, by what the line is.
MIN_ON_PHONE = {"headline": 22.0, "body": 12.5, "eyebrow": 9.5, "button": 10.5, "badge": 11.0}

# How dark the shade behind the words may be, weakest first. Each is tried
# until the words read.
SHADES = (0.38, 0.6, 0.8)
# The same, at the other end of the photograph: a different part of the
# picture behind the words, which is often all a busy picture needs. Only at
# full strength: each try is a browser launch, the worst case is every try,
# and a build should not wait twenty seconds for a hero.
FLIPPED = (0.8,)
# How much what is behind one line of type may vary, as the contrast ratio
# between its lighter and darker parts. Past this the words sit on stripes,
# leaves or a duvet's folds: every pixel can clear the contrast bar and the
# line still cannot be read at a glance, because the eye is given two
# patterns at once.
#
# Set by looking, not by taste: a hero over a pinstriped duvet measured 1.49
# under the strongest shade, and the calibrated critic marked it down for
# type competing with the stripes; under 1.4 it had nothing to say.
MAX_BUSY = 1.4
# The same limit for a hero that could not be drawn, whose words sit on the
# photograph with no shade of their own behind them.
MAX_BUSY_BARE = 2.5
# How much larger the whole hero is drawn when its type is too small on a
# phone, tried in order.
SCALES = (1.0, 1.12, 1.25)

# How tall the hero's picture is drawn, in a 600px email. Kept so the whole
# hero stays under one and a quarter times its width: taller than that and
# the first screen of a phone is one picture with the offer below the fold,
# which the calibrated critic marked down every time it saw it.
OVERLAY_HEIGHT = 600
SPLIT_PHOTO = 260

# Above this a PNG of a photograph is converted for sending.
HEAVY = 450_000


@dataclass
class Drawn:
    """One finished hero: the bytes to store and what was measured."""

    data: bytes
    content_type: str
    art: HeroArt


def _px(value: str, default: float) -> float:
    try:
        return float(str(value).strip().removesuffix("px"))
    except ValueError:
        return default


def _rgb(value: str) -> tuple[int, int, int]:
    text = value.strip()
    found = re.match(r"rgba?\((\d+),\s*(\d+),\s*(\d+)", text)
    if found:
        return int(found.group(1)), int(found.group(2)), int(found.group(3))
    text = text.lstrip("#")
    if len(text) == 3:
        text = "".join(char * 2 for char in text)
    try:
        return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)
    except (ValueError, IndexError):
        return 0, 0, 0


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def _fonts(kit: BrandKit) -> str:
    links = [kit.type.google_href, kit.type.heading_google_href]
    return "".join(f'<link rel="stylesheet" href="{escape(href)}">' for href in links if href)


def page(
    section: Any,
    kit: BrandKit,
    *,
    photo: str,
    layout: str,
    shade: float = SHADES[0],
    scale: float = 1.0,
    flip: bool = False,
) -> str:
    """The hero as a web page. Every value in it comes from the kit.

    `flip` sets the words at the other end of the photograph from where the
    design put them.
    """
    colors, type_ = kit.colors, kit.type
    heading = type_.heading_stack or type_.stack
    italic = "italic" if type_.heading_italic else "normal"

    headline = round(min(max(_px(type_.hero_size, 40) * 1.35, 44), 60) * scale)
    body = round(22 * scale)
    eyebrow = round(16 * scale)
    button = round(17 * scale)

    over_photo = layout == "overlay" and bool(photo)
    if section.block == "hero_text":
        surface = str(getattr(section, "surface", "dark"))
        ground = {
            "dark": colors.primary,
            "accent": colors.sale,
            "soft": colors.tile,
            "page": colors.bg,
        }.get(surface, colors.primary)
        light_ink = contrast_ratio(colors.on_primary, ground) >= contrast_ratio(colors.text, ground)
        ink = colors.on_primary if light_ink else colors.text
    elif layout == "framed":
        ground, ink = colors.bg, colors.text
    else:
        ground, ink = colors.primary, colors.on_primary

    # The button is the inverse of what it sits on, as it is everywhere else.
    button_bg, button_ink = (ink, ground)
    own_button_reads = (
        contrast_ratio(colors.button_text, colors.button_bg) >= 4.5
        and contrast_ratio(colors.button_bg, ground) >= 3
    )
    if not over_photo and own_button_reads:
        button_bg, button_ink = colors.button_bg, colors.button_text
    radius = kit.button.closing_radius if getattr(section, "pill", False) else kit.button.radius
    upper = "uppercase" if kit.button.uppercase else "none"
    align = "center"
    if section.block == "hero_text" and getattr(section, "align", "center") == "left":
        align = "left"
    top = (str(getattr(section, "align", "bottom")) == "top") != flip

    def line(kind: str, text: str, style: str, over: str) -> str:
        if not (text or "").strip():
            return ""
        said = escape(text.strip())
        return f'<div data-type="{kind}" data-over="{over}" style="{style}">{said}</div>'

    over = "photo" if over_photo else "ground"
    words = "".join(
        [
            line(
                "eyebrow",
                section.eyebrow,
                f"font-size:{eyebrow}px;letter-spacing:{type_.eyebrow_tracking};"
                f"text-transform:uppercase;font-weight:500;margin:0 0 {round(18 * scale)}px;"
                "opacity:.92",
                over,
            ),
            line(
                "headline",
                section.headline,
                f"font-family:{heading};font-style:{italic};font-size:{headline}px;"
                f"line-height:{type_.hero_line_height};letter-spacing:{type_.hero_tracking};"
                f"margin:0 0 {round(18 * scale)}px;text-wrap:balance",
                over,
            ),
            line(
                "body",
                section.body,
                f"font-size:{body}px;line-height:1.42;margin:0 auto {round(26 * scale)}px;"
                f"max-width:{470 if align == 'center' else 520}px;text-wrap:pretty"
                + (";margin-left:0" if align == "left" else ""),
                over,
            ),
        ]
    )
    if section.button is not None and section.button.label.strip():
        words += (
            f'<div class="mark" style="display:inline-block;background:{button_bg};'
            f'border-radius:{radius};padding:{round(17 * scale)}px {round(36 * scale)}px">'
            f'<span data-type="button" data-over="button" style="color:{button_ink};'
            f"font-size:{button}px;font-weight:{kit.button.font_weight};"
            f"letter-spacing:{min(_px(kit.button.letter_spacing, 0), 1.5)}px;"
            f'text-transform:{upper};white-space:nowrap">'
            f"{escape(section.button.label.strip())}</span></div>"
        )

    label = str(getattr(section, "badge", "") or "").strip()

    def roundel(place: str) -> str:
        """The offer in a roundel. `place` is where it sits, as CSS.

        Never over the words: on a photograph it takes the corner the words
        are not in, beside a photograph it straddles the seam between the
        band and the picture, and on plain colour it sits above the words.
        """
        if not label:
            return ""
        light = contrast_ratio(colors.on_primary, colors.sale) >= contrast_ratio(
            colors.text, colors.sale
        )
        badge_ink = colors.on_primary if light else colors.text
        size = round((28 if len(label) <= 5 else 20) * scale)
        across = round(108 * scale)
        return (
            f'<div class="mark" style="{place};width:{across}px;height:{across}px;'
            f"border-radius:50%;background:{colors.sale};display:flex;align-items:center;"
            "justify-content:center;text-align:center;transform:rotate(-8deg);"
            'box-shadow:0 6px 18px rgba(0,0,0,.18)">'
            f'<span data-type="badge" data-over="badge" style="color:{badge_ink};'
            f"font-size:{size}px;font-weight:700;line-height:1.05;letter-spacing:-.5px;"
            f'padding:0 8px">{escape(label)}</span></div>'
        )

    picture = (
        f'<img data-photo src="{escape(photo)}" alt="" '
        'style="display:block;width:100%;height:100%;object-fit:cover">'
        if photo
        else ""
    )
    pad = round(44 * scale)
    dark = _rgb(colors.primary)
    shade_rgb = f"{dark[0]},{dark[1]},{dark[2]}"

    if over_photo:
        direction = "to bottom" if top else "to top"
        place = "top:0" if top else "bottom:0"
        corner = "bottom:28px" if top else "top:28px"
        fade = round(110 * scale)
        inner = f"{pad}px {pad}px {fade}px" if top else f"{fade}px {pad}px {round(pad * 1.1)}px"
        # The shade belongs to the words, not to the photograph: it is at
        # full strength behind every line of them and fades out only in the
        # empty space past the last, so the first line is as well covered as
        # the last however long the copy runs. Fading through the words left
        # the lines nearest the picture sitting on whatever was in it.
        body_html = (
            f'<div style="position:relative;height:{round(OVERLAY_HEIGHT * min(scale, 1.1))}px;'
            f'background:{ground}">'
            f'<div style="position:absolute;inset:0">{picture}</div>'
            f'<div style="position:absolute;left:0;right:0;{place};padding:{inner};'
            f"text-align:{align};background:linear-gradient({direction},"
            f"rgba({shade_rgb},{shade}) 0,rgba({shade_rgb},{shade}) calc(100% - {fade}px),"
            f'rgba({shade_rgb},0) 100%)">{words}</div>'
            f"{roundel(f'position:absolute;{corner};right:28px')}</div>"
        )
    elif layout == "split" and photo:
        body_html = (
            f'<div style="background:{ground}">'
            f'<div style="padding:{round(pad * 0.85)}px {pad}px {round(pad * 0.9)}px;'
            f'text-align:{align}">{words}</div>'
            f'<div style="position:relative;height:{round(SPLIT_PHOTO * min(scale, 1.1))}px">'
            f"{picture}"
            f"{roundel('position:absolute;top:0;right:32px;margin-top:-54px')}</div></div>"
        )
    elif layout == "framed" and photo:
        body_html = (
            f'<div style="position:relative;background:{colors.tile};padding:24px 24px 0">'
            f'<div style="height:{round(360 * min(scale, 1.1))}px">{picture}</div>'
            f"{roundel('position:absolute;top:44px;right:44px')}</div>"
            f'<div style="background:{ground};padding:{round(pad * 0.8)}px {pad}px '
            f'{pad}px;text-align:{align}">{words}</div>'
        )
    else:
        # Type on colour: a hairline frame in the ink's own colour is what
        # makes a band of colour read as composed rather than as empty.
        lead = roundel("margin:0 auto 22px" if align == "center" else "margin:0 0 22px")
        body_html = (
            f'<div style="background:{ground};padding:20px">'
            f'<div style="border:1px solid {ink}33;padding:{pad}px {pad}px '
            f'{round(pad * 1.1)}px;text-align:{align}">{lead}{words}</div></div>'
        )

    return (
        '<!doctype html><html><head><meta charset="utf-8">'
        f"{_fonts(kit)}"
        "<style>*{box-sizing:border-box}html,body{margin:0;padding:0}"
        f"#hero{{width:{WIDTH}px;overflow:hidden;font-family:{type_.stack};color:{ink};"
        "-webkit-font-smoothing:antialiased}</style></head>"
        f'<body><div id="hero">{body_html}</div></body></html>'
    )


def _luminance(rgb: tuple[float, float, float]) -> float:
    def channel(value: float) -> float:
        value /= 255
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def _ratio(one: float, two: float) -> float:
    high, low = max(one, two), min(one, two)
    return (high + 0.05) / (low + 0.05)


def lowest_contrast(bare: bytes, lines: list[dict[str, Any]]) -> float:
    """The worst contrast between a line of type and what is behind it.

    Read off the hero photographed without its words. The *least* favourable
    tenth of the pixels behind a line decides it, not their average: white
    type across a picture that is half sky and half roof averages to grey
    and is unreadable over the sky.
    """
    from PIL import Image

    image = Image.open(io.BytesIO(bare)).convert("RGB")
    scale = image.size[0] / WIDTH
    worst = 21.0
    for line in lines:
        if line.get("over") != "photo":
            continue
        left, top, width, height = (float(v) * scale for v in line["box"])
        box = image.crop(
            (
                max(int(left), 0),
                max(int(top), 0),
                min(int(left + width), image.size[0]),
                min(int(top + height), image.size[1]),
            )
        )
        if not box.size[0] or not box.size[1]:
            continue
        box.thumbnail((48, 48))
        ink = _luminance(_rgb(str(line.get("color") or "#fff")))
        pixels: list[tuple[float, float, float]] = list(box.getdata())
        behind = sorted(_luminance(pixel) for pixel in pixels)
        # Light ink is hurt by the brightest pixels behind it, dark by the darkest.
        tenth = max(len(behind) // 10, 1)
        against = behind[-tenth] if ink > 0.5 else behind[tenth - 1]
        worst = min(worst, _ratio(ink, against))
    return round(worst, 2)


def busiest(bare: bytes, lines: list[dict[str, Any]]) -> float:
    """How much the picture varies behind the busiest line of type.

    Read off the hero photographed without its words, shade included: the
    contrast ratio between the lighter and the darker tenth of what is
    behind each line. 1.0 is flat colour. A shade lowers it, which is why a
    stronger shade is the first thing tried.
    """
    from PIL import Image

    image = Image.open(io.BytesIO(bare)).convert("RGB")
    scale = image.size[0] / WIDTH
    worst = 1.0
    for line in lines:
        if line.get("over") != "photo":
            continue
        left, top, width, height = (float(v) * scale for v in line["box"])
        box = image.crop(
            (
                max(int(left), 0),
                max(int(top), 0),
                min(int(left + width), image.size[0]),
                min(int(top + height), image.size[1]),
            )
        )
        if not box.size[0] or not box.size[1]:
            continue
        box.thumbnail((64, 64))
        pixels: list[tuple[float, float, float]] = list(box.getdata())
        behind = sorted(_luminance(pixel) for pixel in pixels)
        tenth = max(len(behind) // 10, 1)
        worst = max(worst, _ratio(behind[-tenth], behind[tenth - 1]))
    return round(worst, 2)


def busy_third(photo: bytes, area: str) -> float:
    """The same measure for a hero that is not drawn: the third of the
    photograph the words are set in, with nothing shading it."""
    from PIL import Image

    image = Image.open(io.BytesIO(photo)).convert("RGB")
    width, height = image.size
    third = height // 3
    top = {"top": 0, "middle": third, "center": third}.get(area, height - third)
    box = image.crop((width // 8, top, width - width // 8, top + third))
    box.thumbnail((64, 64))
    pixels: list[tuple[float, float, float]] = list(box.getdata())
    behind = sorted(_luminance(pixel) for pixel in pixels)
    if not behind:
        return 1.0
    tenth = max(len(behind) // 10, 1)
    return round(_ratio(behind[-tenth], behind[tenth - 1]), 2)


def smallest_on_phone(lines: list[dict[str, Any]]) -> tuple[float, bool]:
    """The smallest type as a phone shows it, and whether every line is big enough."""
    sizes = [(str(line.get("kind")), float(line.get("size") or 0) * ON_A_PHONE) for line in lines]
    if not sizes:
        return 0.0, True
    fine = all(size >= MIN_ON_PHONE.get(kind, 11.0) for kind, size in sizes)
    return round(min(size for _, size in sizes), 1), fine


def _photograph(settings: Settings, html: str) -> tuple[dict[str, Any], bytes, bytes]:
    """Run the browser over one page. Raises `RuntimeError` if it cannot."""
    reason = shots.available(settings)
    root = shots.harness()
    if not reason and not (root / SCRIPT).is_file():
        reason = f"the hero script is not in this image ({root / SCRIPT})"
    if reason:
        raise RuntimeError(reason)
    with tempfile.TemporaryDirectory() as work:
        source = Path(work) / "hero.html"
        source.write_text(html, encoding="utf-8")
        try:
            done = subprocess.run(
                ["node", str(root / SCRIPT), str(source), work],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=TIMEOUT_SECONDS,
                check=False,
                env={
                    **os.environ,
                    "SENDOX_PLAYWRIGHT_DIR": str(shots._playwright_in(root) or root),
                },
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"the browser did not answer in {TIMEOUT_SECONDS}s") from exc
        if done.returncode != 0:
            raise RuntimeError(f"the browser failed: {(done.stderr or done.stdout)[:300]}")
        try:
            measured = json.loads(done.stdout)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"the hero's measurements could not be read: {exc}") from exc
        return (
            measured,
            (Path(work) / "hero.png").read_bytes(),
            (Path(work) / "bare.png").read_bytes(),
        )


def _for_sending(png: bytes, has_photo: bool) -> tuple[bytes, str]:
    """The picture as it is sent. A PNG of a photograph is megabytes; type on
    flat colour is kilobytes and stays as it was drawn."""
    if not has_photo or len(png) <= HEAVY:
        return png, "image/png"
    from PIL import Image

    buffer = io.BytesIO()
    Image.open(io.BytesIO(png)).convert("RGB").save(
        buffer, format="JPEG", quality=88, optimize=True, progressive=True
    )
    return buffer.getvalue(), "image/jpeg"


def name_for(data: bytes, content_type: str) -> str:
    kind = "jpg" if content_type == "image/jpeg" else "png"
    return f"{hashlib.sha256(data).hexdigest()[:24]}-hero.{kind}"


def draw(
    settings: Settings,
    section: Any,
    kit: BrandKit,
    *,
    photograph: Any = None,
) -> Drawn:
    """Compose, photograph and check one hero. Raises `RuntimeError` if it cannot.

    `photograph` stands in for the browser in tests: a function from a page
    to (measurements, the hero, the hero without its words).
    """
    take = photograph or (lambda html: _photograph(settings, html))
    photo = ""
    if section.block == "hero_overlay":
        photo = str(getattr(section, "photo", "") or section.image_url or "")
    wanted = str(getattr(section, "composition", "overlay")) if photo else "type"
    # What is tried, in order, until the words both read and sit on something
    # calm: a stronger shade; the other end of the photograph, which is a
    # different picture behind them; and last, the words off the photograph
    # altogether, on a band of the brand's colour.
    tried: list[tuple[str, float, bool]] = (
        [("overlay", shade, False) for shade in SHADES]
        + [("overlay", shade, True) for shade in FLIPPED]
        + [("split", 0.0, False)]
        if wanted == "overlay"
        else [(wanted, 0.0, False)]
    )

    last: tuple[dict[str, Any], bytes, str, float, float] | None = None
    sizes = list(SCALES)
    for layout, shade, flip in tried:
        # A size that was too small once is too small at every shade.
        for scale in tuple(sizes):
            measured, hero, bare = take(
                page(
                    section,
                    kit,
                    photo=photo,
                    layout=layout,
                    shade=shade or SHADES[0],
                    scale=scale,
                    flip=flip,
                )
            )
            if photo and measured.get("photo") is False:
                raise RuntimeError("the hero's photograph did not load")
            smallest, readable_size = smallest_on_phone(measured.get("type") or [])
            if readable_size:
                break
            if len(sizes) > 1:
                sizes.remove(scale)
        contrast = lowest_contrast(bare, measured.get("type") or [])
        busy = busiest(bare, measured.get("type") or [])
        last = (measured, hero, layout, contrast, busy)
        if contrast >= MIN_CONTRAST and busy <= MAX_BUSY:
            break
        log.info(
            "hero_art.words_not_clear",
            layout=layout,
            shade=shade,
            flipped=flip,
            contrast=contrast,
            busy=busy,
        )

    assert last is not None
    measured, hero, layout, contrast, busy = last
    data, content_type = _for_sending(hero, bool(photo))
    return Drawn(
        data=data,
        content_type=content_type,
        art=HeroArt(
            url="",
            width=WIDTH,
            height=int(measured.get("height") or 0),
            layout=layout,
            contrast=min(contrast, 21.0),
            busy=busy,
            smallest_on_phone=smallest,
        ),
    )
