"""From an uploaded file to a reference waiting for a person to approve it.

One function does the whole of it per file, because every stage needs the one
before it and a chain that fails in the middle leaves a row nobody can read.
A failure stops at a known point and says why, in words an operator can act
on.

The order:

1. **Take the raw file** out of the inbox prefix, where the upload put it.
2. **Make a picture of the email.** An `.eml` is cleaned, its images rehosted,
   and the result photographed in a real browser at 600px and 375px. A
   screenshot or a PDF is already a picture; a PDF's first page becomes one.
3. **Derive** the spec and the tags from that picture, with Opus 5.5.
4. **Render the derived spec** in a kit belonging to nobody, and photograph
   that too. This is the step that keeps unbuildable descriptions out.
5. **Compare** the two pictures, and **flag** what a person should look at.

Nothing here approves anything. The row ends up `ready` with everything a
reviewer needs beside it, or `failed` with a reason.
"""

from __future__ import annotations

import hashlib
import io
import subprocess
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

import structlog
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sendox_api.config import Settings
from sendox_api.models import EmailTemplate, ImportKind, ImportStatus, LibraryImport
from sendox_api.services import asset_store, eml, library_derive, library_media

log = structlog.get_logger(__name__)

INBOX_PREFIX = "library-inbox"
SHOT_PREFIX = "library/shots"

# What an upload may be. Checked on the bytes where possible rather than on
# the name, since the name is thrown away.
ALLOWED = {
    "eml": ImportKind.EML,
    "png": ImportKind.IMAGE,
    "jpg": ImportKind.IMAGE,
    "jpeg": ImportKind.IMAGE,
    "pdf": ImportKind.PDF,
}


class CannotProcess(RuntimeError):
    """Something a person needs to know about, phrased for them."""


@dataclass
class Shots:
    wide: bytes
    narrow: bytes


class AlreadyHere(CannotProcess):
    """This exact file is already in the queue."""


def accept(
    settings: Settings,
    session: Session,
    *,
    suffix: str,
    data: bytes,
    note: str = "",
    uploaded_by: uuid.UUID | None = None,
) -> LibraryImport:
    """Store the raw upload privately and open a row for it.

    The uploaded filename never reaches here. The operator's exports are named
    after the account they came from, so the name carries a personal address;
    the object is named after the row instead. What is kept is what a person
    needs to tell one row from another before anything has read it: the kind,
    the size, the time, and a thumbnail where the file is a picture.
    """
    kind = ALLOWED.get(suffix.lower().lstrip("."))
    if kind is None:
        raise CannotProcess(f"{suffix} is not a kind of file this can read")

    digest = hashlib.sha256(data).hexdigest()
    twin = session.scalars(
        select(LibraryImport).where(
            LibraryImport.digest == digest,
            LibraryImport.status != ImportStatus.REJECTED,
        )
    ).first()
    if twin is not None:
        # Byte-identical to something already here. Two vision calls and two
        # browser runs is too much to spend on a double-click.
        raise AlreadyHere("this exact file is already in the queue")

    row = LibraryImport(kind=kind, status=ImportStatus.UPLOADED, source_note=note[:2000])
    row.digest = digest
    row.size_bytes = len(data)
    row.uploaded_by = uploaded_by
    session.add(row)
    session.flush()

    row.inbox_key = f"{INBOX_PREFIX}/{row.id.hex}.{suffix.lower().lstrip('.')}"
    asset_store.put(
        settings,
        row.inbox_key,
        data,
        content_type="message/rfc822" if kind is ImportKind.EML else f"application/{suffix}",
        cache_control="private, max-age=0, no-store",
    )
    if kind is ImportKind.IMAGE:
        thumb = _thumbnail(data)
        if thumb is not None:
            row.shot_thumb_key = f"{SHOT_PREFIX}/{row.id.hex}-thumb.png"
            asset_store.put(
                settings,
                row.shot_thumb_key,
                thumb,
                content_type="image/png",
                cache_control=asset_store.LIBRARY_CACHE,
            )

    session.flush()
    log.info("library_import.accepted", id=str(row.id), kind=kind.value, bytes=len(data))
    return row


def _thumbnail(data: bytes, width: int = 320) -> bytes | None:
    """A small picture of the upload, for the queue.

    Made at accept time rather than after processing, because the whole point
    is to tell rows apart *before* the model has read them — thirty-five rows
    reading "image · (unread)" are thirty-five identical rows.
    """
    try:
        from PIL import Image as Pillow

        image = Pillow.open(io.BytesIO(data))
        image.thumbnail((width, width * 4))
        out = io.BytesIO()
        image.convert("RGB").save(out, format="PNG", optimize=True)
        return out.getvalue()
    except Exception:  # noqa: BLE001 — a thumbnail is a convenience, not a gate
        return None


def _pdf_first_page(data: bytes) -> bytes:
    """The first page as a PNG, which is the whole email in every export.

    Through poppler's `pdftoppm` rather than a Python PDF library: nothing in
    this project rasterises PDFs, and adding a renderer to the image for one
    import path is a worse trade than depending on a binary the worker image
    can install. If it is missing, that is a deployment fact and the operator
    is told it rather than shown a mysterious failure.
    """
    with tempfile.TemporaryDirectory() as work:
        source = Path(work) / "in.pdf"
        source.write_bytes(data)
        try:
            done = subprocess.run(
                [
                    "pdftoppm",
                    "-png",
                    "-r",
                    "110",
                    "-f",
                    "1",
                    "-l",
                    "1",
                    str(source),
                    str(Path(work) / "page"),
                ],
                capture_output=True,
                timeout=60,
                check=False,
            )
        except FileNotFoundError as exc:
            raise CannotProcess(
                "PDFs need poppler's pdftoppm, which is not installed on this worker"
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise CannotProcess("the PDF took too long to rasterise") from exc
        if done.returncode != 0:
            raise CannotProcess(f"the PDF could not be read: {done.stderr.decode()[:200]}")
        pages = sorted(Path(work).glob("page*.png"))
        if not pages:
            raise CannotProcess("the PDF produced no page")
        return pages[0].read_bytes()


def crop_to(data: bytes, box: dict[str, float] | None) -> bytes:
    """Trim a screenshot to the email, dropping the client's own furniture.

    The box comes back from the derivation as fractions, because the model is
    already looking at the picture and asking twice costs a second call per
    file. A box that is not sane is ignored rather than guessed at — a crop
    that removes half the email is worse than a reference with a toolbar in it.
    """
    if not box:
        return data
    try:
        from PIL import Image as Pillow

        image = Pillow.open(io.BytesIO(data))
        width, height = image.size
        left = max(0.0, min(1.0, float(box.get("left", 0.0))))
        right = max(0.0, min(1.0, float(box.get("right", 1.0))))
        top = max(0.0, min(1.0, float(box.get("top", 0.0))))
        bottom = max(0.0, min(1.0, float(box.get("bottom", 1.0))))
    except Exception:  # noqa: BLE001 — a bad box is not worth a stack trace
        return data

    # Keep at least half the picture in both directions, or the box is wrong.
    if right - left < 0.5 or bottom - top < 0.5:
        log.info("library_import.crop_refused", box=box)
        return data

    out = io.BytesIO()
    image.crop(
        (int(left * width), int(top * height), int(right * width), int(bottom * height))
    ).convert("RGB").save(out, format="PNG")
    log.info("library_import.cropped", box=box)
    return out.getvalue()


def _photograph(settings: Settings, html: str, where: Path) -> Shots:
    from sendox_api.design import shots as shot_taker

    reason = shot_taker.available(settings)
    if reason:
        raise CannotProcess(f"the email cannot be photographed: {reason}")
    taken = shot_taker.take(settings, html, where)
    wide = next((one for one in taken if one.width >= 600), None)
    narrow = next((one for one in taken if one.width < 600), None)
    if wide is None:
        raise CannotProcess("the browser produced no wide photograph")
    return Shots(
        wide=Path(wide.path).read_bytes(),
        narrow=Path(narrow.path).read_bytes() if narrow else b"",
    )


@dataclass(frozen=True)
class StandIn:
    """A product that exists only so a reference can be drawn.

    The renderer resolves products from the synced catalogue, by id, because a
    price the model retyped is a price nobody checked. That is right for an
    email being sent and impossible for a reference: it describes somebody
    else's shop, whose products are in no catalogue here.

    Without these, every product block renders as nothing — a six-band email
    comes back as two bands and the comparison reports, correctly, that the
    description lost the design. So the id carries the product's visible name
    and this stands in for it, with no price at all rather than an invented
    one.
    """

    title: str
    url: str = ""
    image_url: str | None = None
    price: str = ""
    compare_at: str = ""
    swatches: tuple[tuple[str, str], ...] = ()
    colour_names: tuple[str, ...] = ()
    badged: bool = False


def placeholder(label: str, width: int, height: int, *, dark: bool = False) -> str:
    """A grey rectangle that says what photograph belongs in it.

    A reference imported as a picture has no photographs to draw, and the
    renderer — rightly, for an email being sent — drops a band that has no
    picture. On a review card that meant a hero, two split panels and a row
    of products became blank space, and the reviewer was asked to judge a
    structure they could not see. So the slot is drawn, labelled, and plainly
    not a photograph.

    A data URI rather than a hosted file: it is the importer's own drawing,
    nothing has to be fetched, and no URL exists for it to end up in a spec.
    `dark` is for a hero, whose words are set in the kit's light colour.
    """
    fill, ink = ("#8d8d8d", "#f2f2f2") if dark else ("#dcdcdc", "#6b6b6b")
    size = max(13, min(22, width // 16))
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}"'
        f' viewBox="0 0 {width} {height}">'
        f'<rect width="{width}" height="{height}" fill="{fill}"/>'
        f'<rect x="6" y="6" width="{width - 12}" height="{height - 12}" fill="none"'
        f' stroke="{ink}" stroke-width="1" stroke-dasharray="6 5" opacity="0.6"/>'
        f'<text x="{width // 2}" y="{height * 0.3 if dark else height / 2:.0f}"'
        f' font-family="Helvetica, Arial, sans-serif" font-size="{size}"'
        f' fill="{ink}" text-anchor="middle" dominant-baseline="middle">{label}</text>'
        "</svg>"
    )
    return "data:image/svg+xml," + quote(svg, safe="")


def with_placeholders(spec: Any) -> Any:
    """The spec, with every empty image slot drawn as a labelled placeholder.

    Only for the picture of a reference. The stored spec keeps its empty
    strings: a placeholder that reached the library would be a grey box in
    somebody's moodboard.
    """
    sections = []
    for section in spec.sections:
        kind = getattr(section, "block", "")
        empty = not (getattr(section, "image_url", "") or "").strip()
        if kind == "hero_overlay" and empty:
            height = int("".join(ch for ch in section.height if ch.isdigit()) or 0) or 520
            section = section.model_copy(
                update={"image_url": placeholder("hero image", 600, height, dark=True)}
            )
        elif kind == "photo_panel" and empty:
            section = section.model_copy(update={"image_url": placeholder("image", 300, 320)})
        elif kind == "lifestyle_image" and empty:
            section = section.model_copy(
                update={"image_url": placeholder("lifestyle image", 556, 360)}
            )
        elif kind == "image_row":
            section = section.model_copy(
                update={
                    "images": [
                        one
                        if one.image_url.strip()
                        else one.model_copy(update={"image_url": placeholder("image", 300, 300)})
                        for one in section.images
                    ]
                }
            )
        sections.append(section)
    return spec.model_copy(update={"sections": sections})


def stand_ins(spec: Any) -> dict[str, Any]:
    """One stand-in per product the derived spec refers to."""
    from sendox_api.design.renderer import _refs

    out: dict[str, Any] = {}
    for section in getattr(spec, "sections", None) or []:
        for ref in _refs(section):
            if ref.product_id in out:
                continue
            # `meta` is where the importer is told to put the visible name;
            # the id is a slug of it, so it reads tolerably either way.
            name = (getattr(ref, "meta", "") or ref.product_id.replace("-", " ")).strip()
            out[ref.product_id] = StandIn(
                title=name[:120],
                image_url=placeholder("product image", 400, 400),
                # So a reference's colour strip is drawn as one: with no
                # colours at all the block, rightly, draws nothing.
                colour_names=("colour", "colour", "colour"),
            )
    return out


def settle_brand(session: Session, brand: str) -> str:
    """One spelling per brand, chosen by whoever got there first.

    The first batch produced `Beechtree` and `BEECHTREE` from two emails by
    the same shop, which is two brands to the over-representation flag and two
    rows in the library's own counts. Matching case-insensitively and reusing
    the established spelling fixes that without mangling the brands whose
    capitals are real — COCUNAT and HOPR are not typing errors, and
    title-casing them would be.
    """
    wanted = (brand or "").strip()
    if not wanted:
        return ""
    known = {
        (row.source_brand or "").strip().lower(): (row.source_brand or "").strip()
        for row in session.scalars(select(LibraryImport))
        if (row.source_brand or "").strip()
    }
    for row in session.scalars(select(EmailTemplate).where(EmailTemplate.kind == "reference")):
        if (row.source_brand or "").strip():
            known.setdefault(row.source_brand.strip().lower(), row.source_brand.strip())
    return known.get(wanted.lower(), wanted)


def library_shapes(session: Session) -> dict[str, list[str]]:
    """Slug to block sequence, for the duplicate check.

    The six references with specs in `design/references.py`, plus every import
    already approved. A duplicate of something approved last week is the case
    this will actually meet.
    """
    from sendox_api.design import references

    shapes: dict[str, list[str]] = {
        slug: [str(section.block) for section in spec.sections]
        for slug, spec in references.REFERENCES.items()
    }
    for row in session.scalars(
        select(LibraryImport).where(LibraryImport.status == ImportStatus.APPROVED)
    ):
        blocks = [str(section.get("block")) for section in (row.spec or {}).get("sections") or []]
        if blocks:
            shapes[row.approved_slug or f"import-{row.id.hex[:8]}"] = blocks
    return shapes


def library_counts(session: Session) -> tuple[dict[str, int], dict[str, int]]:
    """How many references each brand and each industry already has."""
    brands = dict(
        session.execute(
            select(EmailTemplate.source_brand, func.count())
            .where(EmailTemplate.kind == "reference")
            .group_by(EmailTemplate.source_brand)
        ).all()
    )
    industries = dict(
        session.execute(
            select(EmailTemplate.industry, func.count())
            .where(EmailTemplate.kind == "reference")
            .group_by(EmailTemplate.industry)
        ).all()
    )
    return {k: int(v) for k, v in brands.items() if k}, {
        k: int(v) for k, v in industries.items() if k
    }


def pair(session: Session, row: LibraryImport) -> LibraryImport | None:
    """Link a screenshot to the `.eml` of the same email, and keep the render.

    Matched on the subject, which the `.eml` carries in its headers and which
    the derivation reads off a screenshot into `spec.title`. Both rows survive
    and point at each other; the `.eml` one is the reference, because its
    images are real and its HTML was rendered rather than photographed through
    somebody's mail client.
    """
    subject = (row.subject or (row.spec or {}).get("title") or "").strip().lower()
    if len(subject) < 8:
        return None

    for other in session.scalars(
        select(LibraryImport).where(
            LibraryImport.id != row.id,
            LibraryImport.paired_with.is_(None),
            LibraryImport.status.in_([ImportStatus.READY, ImportStatus.APPROVED]),
        )
    ):
        theirs = (other.subject or (other.spec or {}).get("title") or "").strip().lower()
        if not theirs or theirs != subject or other.kind == row.kind:
            continue
        row.paired_with, other.paired_with = other.id, row.id
        session.flush()
        log.info("library_import.paired", one=str(row.id), two=str(other.id), subject=subject[:60])
        return other
    return None


def mark(settings: Settings, import_id: uuid.UUID, status: ImportStatus, failure: str = "") -> None:
    """Record a status change in a transaction of its own, immediately.

    This is not tidiness. The first production batch sat at `uploaded` for an
    hour while the worker was visibly busy, because the whole of `process` ran
    inside one transaction: the move to `processing` was flushed and never
    committed, so no other connection could see it, and a row went from
    `uploaded` straight to `ready` with nothing in between.

    The same transaction held the *failure* path, so a task that crashed rolled
    back the reason it crashed along with everything else — leaving a row at
    `uploaded` for ever with nothing anywhere saying why.
    """
    from sendox_api.db import owner_session

    with owner_session(settings) as session:
        row = session.get(LibraryImport, import_id)
        if row is None:
            return
        row.status = status
        if failure:
            row.failure = failure[:2000]
        elif status is ImportStatus.READY:
            row.failure = ""


async def process(settings: Settings, session: Session, import_id: uuid.UUID) -> LibraryImport:
    """Everything, for one file. Never raises: a failure lands on the row.

    `session` carries the work — the derived spec, the logs, the shots. The
    status transitions go through `mark`, which commits each one on its own so
    that a queue of thirty-five files reports what it is doing while it does
    it.
    """
    row = session.get(LibraryImport, import_id)
    if row is None:
        raise CannotProcess("that import is not here any more")

    mark(settings, import_id, ImportStatus.PROCESSING)
    session.expire(row)

    try:
        await _run(settings, session, row)
        row.status = ImportStatus.READY
        row.failure = ""
    except CannotProcess as exc:
        row.status = ImportStatus.FAILED
        row.failure = str(exc)[:2000]
        log.info("library_import.failed", id=str(row.id), why=row.failure)
    except Exception as exc:  # noqa: BLE001 — one file failing is a result
        row.status = ImportStatus.FAILED
        row.failure = f"{type(exc).__name__}: {exc}"[:2000]
        log.warning("library_import.failed", id=str(row.id), why=row.failure)
    session.flush()
    return row


async def redraw(settings: Settings, session: Session, import_id: uuid.UUID) -> LibraryImport:
    """Draw the stored spec again and compare it again. Derives nothing.

    For when the *drawing* changes and the description has not: a renderer
    fix, or placeholders where there was blank space. Processing the file
    again would also work and would also throw away a spec somebody has
    already read and may have corrected, at the price of a second vision call
    to get back roughly what was there.
    """
    from sendox_api.design import renderer as block_renderer
    from sendox_api.design.spec import EmailSpec

    row = session.get(LibraryImport, import_id)
    if row is None:
        raise CannotProcess("that import is not here any more")
    try:
        spec = EmailSpec.model_validate(row.spec)
    except ValueError as exc:
        raise CannotProcess("there is no valid spec to draw") from exc
    original = asset_store.fetch(settings, row.shot_wide_key) if row.shot_wide_key else None
    if original is None:
        raise CannotProcess("the photograph of the original is gone")

    built = await block_renderer.render(
        settings, with_placeholders(spec), library_derive.neutral_kit(), stand_ins(spec)
    )
    if not built.html:
        raise CannotProcess(f"the spec did not compile: {'; '.join(built.errors or [])[:300]}")

    picture_only = row.kind is not ImportKind.EML
    with tempfile.TemporaryDirectory(prefix="sendox-redraw-") as work:
        ours = _photograph(settings, built.html, Path(work) / "ours")
    row.compare_verdict, row.compare_note = await library_derive.compare(
        settings,
        session,
        row.id,
        original=original,
        ours=ours.wide,
        picture_only=picture_only,
    )
    row.shot_ours_key = f"{SHOT_PREFIX}/{row.id.hex}-ours.png"
    asset_store.put(
        settings,
        row.shot_ours_key,
        ours.wide,
        content_type="image/png",
        cache_control=asset_store.LIBRARY_CACHE,
    )
    session.flush()
    return row


async def _run(settings: Settings, session: Session, row: LibraryImport) -> None:
    raw = asset_store.fetch(settings, row.inbox_key)
    if raw is None:
        raise CannotProcess("the uploaded file is no longer in the inbox")

    # Everything derived is cleared before deriving it again. Without this a
    # re-run that fails keeps the previous run's render and verdict, and the
    # review card — and the report I write from it — says "render: yes,
    # compare: close" about a run that produced neither. I reported exactly
    # that about two files before noticing.
    row.spec = {}
    row.structure = []
    row.shot_ours_key = ""
    row.compare_verdict = ""
    row.compare_note = ""
    row.flags = []

    image_urls: tuple[str, ...] = ()
    image_sizes: dict[str, tuple[int, int]] = {}
    missing_images = 0
    render_errors: list[str] = []
    picture_only = row.kind is not ImportKind.EML

    with tempfile.TemporaryDirectory(prefix="sendox-import-") as work:
        if row.kind is ImportKind.EML:
            try:
                cleaned = eml.clean(raw)
            except eml.CannotRead as exc:
                raise CannotProcess(str(exc)) from exc

            html = cleaned.html
            rehosted = await library_media.rehost(settings, cleaned.remote_images)
            html = library_media.rewrite(html, rehosted)
            # Images the file carried need no network at all.
            for item in cleaned.inline_images:
                stored, media_type, animated = library_media.first_frame(item.data)
                rehosted.animated = rehosted.animated or animated
                key = f"{library_media.PREFIX}/{uuid.uuid4().hex[:20]}.png"
                url = asset_store.put(
                    settings,
                    key,
                    stored,
                    content_type=media_type,
                    cache_control=asset_store.LIBRARY_CACHE,
                )
                html = html.replace(f"cid:{item.cid}", url)
                rehosted.by_source[f"cid:{item.cid}"] = url

            row.cleaned_html = html
            row.subject = cleaned.subject
            row.animated = rehosted.animated
            image_urls = tuple(rehosted.by_source.values())
            image_sizes = dict(rehosted.sizes)
            missing_images = len(rehosted.failures)
            shots = _photograph(settings, html, Path(work) / "original")
            original = shots.wide
            narrow = shots.narrow
        else:
            original = _pdf_first_page(raw) if row.kind is ImportKind.PDF else raw
            narrow = b""

        derived = await library_derive.derive(
            settings,
            session,
            row.id,
            shot=original,
            image_urls=image_urls,
            image_sizes=image_sizes,
            note=row.source_note,
            picture_only=picture_only,
        )

        # A screenshot of an email inside a mail client carries the client's
        # furniture and, often, the account's own address in a corner. The
        # derivation reports where the email is; this trims to it.
        if picture_only:
            original = crop_to(original, derived.crop)

        row.spec = derived.spec
        row.structure = derived.structure
        row.email_type = derived.email_type
        row.industry = derived.industry
        row.layout_pattern = derived.layout_pattern
        row.why_it_works = derived.why_it_works
        row.source_brand = settle_brand(session, derived.source_brand)
        if not row.subject:
            row.subject = str((derived.spec or {}).get("title") or "")[:300]

        rendered_html = ""
        spec = derived.as_email_spec()
        if spec is not None:
            from sendox_api.design import renderer as block_renderer

            built = await block_renderer.render(
                settings, with_placeholders(spec), library_derive.neutral_kit(), stand_ins(spec)
            )
            rendered_html = built.html or ""
            # MJML validates strictly and refuses the whole document for one
            # bad attribute, so "did not compile" on its own sends a reviewer
            # looking at a spec that is almost entirely fine. Its complaint is
            # specific — `mj-hero height has invalid value` — and belongs on
            # the card.
            render_errors = list(built.errors or [])

        if rendered_html:
            ours = _photograph(settings, rendered_html, Path(work) / "ours")
            row.compare_verdict, row.compare_note = await library_derive.compare(
                settings,
                session,
                row.id,
                original=original,
                ours=ours.wide,
                picture_only=picture_only,
            )
            row.shot_ours_key = f"{SHOT_PREFIX}/{row.id.hex}-ours.png"
            asset_store.put(
                settings,
                row.shot_ours_key,
                ours.wide,
                content_type="image/png",
                cache_control=asset_store.LIBRARY_CACHE,
            )

        row.shot_wide_key = f"{SHOT_PREFIX}/{row.id.hex}-600.png"
        asset_store.put(
            settings,
            row.shot_wide_key,
            original,
            content_type="image/png",
            cache_control=asset_store.LIBRARY_CACHE,
        )
        if narrow:
            row.shot_narrow_key = f"{SHOT_PREFIX}/{row.id.hex}-375.png"
            asset_store.put(
                settings,
                row.shot_narrow_key,
                narrow,
                content_type="image/png",
                cache_control=asset_store.LIBRARY_CACHE,
            )

    brands, industries = library_counts(session)
    row.flags = library_derive.flags(
        derived=derived,
        rendered_html=rendered_html,
        render_errors=render_errors,
        missing_images=missing_images,
        picture_only=picture_only,
        existing_shapes=library_shapes(session),
        brand_counts=brands,
        industry_counts=industries,
    )
    if derived.address_visible:
        row.flags = [
            *row.flags,
            {
                "code": "address_visible",
                "detail": (
                    "an email address was visible in the upload - check the crop before approving"
                ),
            },
        ]
    session.flush()
    pair(session, row)
