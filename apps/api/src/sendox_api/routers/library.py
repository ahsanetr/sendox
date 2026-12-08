"""The operator's reference library: upload, review, approve.

Every route here is behind `PlatformAdmin`, which 404s rather than 403s and
keeps the router out of the schema — a merchant should not be able to tell
this exists, let alone probe it. The library is global, so none of this is
tenant-scoped and all of it reads and writes through `owner_session`, the
privileged path, because the application role is deliberately read-only on
the shared library.

Approval is the only route that writes `email_templates`, and it refuses
anything whose derived spec will not validate. That is the whole bargain of
the importer: a reference the composer cannot borrow from is worse than no
reference, because it still gets shown and still spends attention.
"""

from __future__ import annotations

import re
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from sendox_api.db import owner_session
from sendox_api.dependencies import PlatformAdmin, SettingsDep
from sendox_api.models import (
    EmailTemplate,
    ImportStatus,
    LibraryImport,
    LibraryImportLog,
)
from sendox_api.services import asset_store, library_import, library_tags, templates

router = APIRouter(prefix="/admin/library", tags=["library"], include_in_schema=False)

# One upload is one email. Thirty-odd of them is a batch, and a browser that
# sends five hundred is a mistake rather than an ambition.
MAX_FILES = 60
MAX_BYTES = 25 * 1024 * 1024


class TagEdit(BaseModel):
    """What a reviewer may correct. Admins never *label* — they fix."""

    email_type: str | None = Field(default=None, max_length=40)
    industry: str | None = Field(default=None, max_length=60)
    layout_pattern: str | None = Field(default=None, max_length=40)
    why_it_works: str | None = None
    source_brand: str | None = Field(default=None, max_length=120)


def _row(row: LibraryImport) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "kind": row.kind.value,
        "status": row.status.value,
        "subject": row.subject,
        "source_brand": row.source_brand,
        "email_type": row.email_type,
        "industry": row.industry,
        "layout_pattern": row.layout_pattern,
        "why_it_works": row.why_it_works,
        "structure": row.structure,
        "flags": row.flags,
        "animated": row.animated,
        "compare_verdict": row.compare_verdict,
        "compare_note": row.compare_note,
        "failure": row.failure,
        "source_note": row.source_note,
        "paired_with": str(row.paired_with) if row.paired_with else None,
        "approved_slug": row.approved_slug,
        "has_spec": bool(row.spec),
        "sections": len((row.spec or {}).get("sections") or []),
        # What the file is, for a row nothing has read yet.
        "size_bytes": row.size_bytes,
        "thumb": f"/admin/library/imports/{row.id}/shot/thumb" if row.shot_thumb_key else None,
        # Served by this API, never from the bucket: these are pictures of
        # somebody's mail.
        "shot_wide": f"/admin/library/imports/{row.id}/shot/wide" if row.shot_wide_key else None,
        "shot_narrow": (
            f"/admin/library/imports/{row.id}/shot/narrow" if row.shot_narrow_key else None
        ),
        "shot_ours": f"/admin/library/imports/{row.id}/shot/ours" if row.shot_ours_key else None,
        "at": row.created_at.isoformat(),
    }


@router.post("/imports", status_code=status.HTTP_202_ACCEPTED, summary="Upload files to import")
async def upload(
    operator: PlatformAdmin,
    settings: SettingsDep,
    files: Annotated[list[UploadFile], File()],
    note: Annotated[str, Form()] = "",
) -> dict[str, Any]:
    """Accept a batch and hand each file to the worker.

    Accepted rather than created: each file is two vision calls and two
    browser runs, which is minutes. The rows come back immediately so the
    page can start polling.
    """
    if len(files) > MAX_FILES:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"{len(files)} files at once; {MAX_FILES} is the limit",
        )

    from sendox_api.tasks import import_library_file

    accepted: list[dict[str, Any]] = []
    refused: list[dict[str, str]] = []
    with owner_session(settings) as session:
        for item in files:
            data = await item.read()
            if not data:
                refused.append({"why": "the file was empty"})
                continue
            if len(data) > MAX_BYTES:
                refused.append(
                    {
                        "why": (
                            f"{len(data) / 1048576:.1f}MB is over the "
                            f"{MAX_BYTES // 1048576}MB limit for one file"
                        ),
                        "code": "too_large",
                    }
                )
                continue
            # The suffix is all that is taken from the name. The name itself
            # is the operator's own export, and those carry an address.
            suffix = (item.filename or "").rsplit(".", 1)[-1].lower()
            try:
                row = library_import.accept(
                    settings,
                    session,
                    suffix=suffix,
                    data=data,
                    note=note,
                    uploaded_by=operator.id,
                )
            except library_import.AlreadyHere as exc:
                refused.append({"why": str(exc), "code": "duplicate"})
                continue
            except library_import.CannotProcess as exc:
                refused.append({"why": str(exc)})
                continue
            accepted.append(_row(row))
        session.commit()

    # A different name from the upload loop above: `item` was an `UploadFile`
    # there and a row dict here, and reusing it typed one as the other.
    for queued in accepted:
        import_library_file.delay(queued["id"])

    return {"accepted": accepted, "refused": refused}


@router.get("/limits", summary="What the uploader will accept")
async def limits(operator: PlatformAdmin) -> dict[str, Any]:
    """So the page can refuse a file before spending minutes sending it.

    The first production batch was 79MB in a single request. One file at a
    time is the fix for that; knowing the ceiling before starting is the fix
    for the 8MB screenshot that would have been refused at the end of it.
    """
    del operator
    return {
        "max_bytes": MAX_BYTES,
        "max_files": MAX_FILES,
        "accepts": sorted(library_import.ALLOWED),
    }


@router.get("/imports", summary="The review queue")
async def queue(operator: PlatformAdmin, settings: SettingsDep) -> dict[str, Any]:
    del operator
    with owner_session(settings) as session:
        rows = session.scalars(
            select(LibraryImport).order_by(LibraryImport.created_at.desc()).limit(200)
        ).all()
        counts: dict[str, int] = {}
        for row in rows:
            counts[row.status.value] = counts.get(row.status.value, 0) + 1
        return {"imports": [_row(row) for row in rows], "counts": counts}


@router.get("/imports/{import_id}", summary="One import, with what the model was asked")
async def one(
    import_id: uuid.UUID, operator: PlatformAdmin, settings: SettingsDep
) -> dict[str, Any]:
    del operator
    with owner_session(settings) as session:
        row = session.get(LibraryImport, import_id)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Not Found")
        logs = session.scalars(
            select(LibraryImportLog)
            .where(LibraryImportLog.import_id == import_id)
            .order_by(LibraryImportLog.created_at)
        ).all()
        return {
            **_row(row),
            "spec": row.spec,
            # The whole prompt, both halves, and the reply. This is here so a
            # bad derivation can be read rather than guessed at.
            "logs": [
                {
                    "stage": log.stage,
                    "model": log.model,
                    "system": log.system,
                    "prompt": log.prompt,
                    "response": log.response,
                    "input_tokens": log.input_tokens,
                    "output_tokens": log.output_tokens,
                    "latency_ms": log.latency_ms,
                    "error": log.error,
                    "at": log.created_at.isoformat(),
                }
                for log in logs
            ],
        }


@router.get("/imports/{import_id}/shot/{which}", summary="A photograph of an import")
async def shot(
    import_id: uuid.UUID, which: str, operator: PlatformAdmin, settings: SettingsDep
) -> Response:
    del operator
    if which not in ("wide", "narrow", "ours", "thumb"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Not Found")
    with owner_session(settings) as session:
        row = session.get(LibraryImport, import_id)
        key = (
            {
                "wide": row.shot_wide_key,
                "narrow": row.shot_narrow_key,
                "ours": row.shot_ours_key,
                "thumb": row.shot_thumb_key,
            }[which]
            if row
            else ""
        )
    if not key:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Not Found")
    data = asset_store.fetch(settings, key)
    if data is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Not Found")
    return Response(
        content=data, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"}
    )


@router.patch("/imports/{import_id}", summary="Correct what was inferred")
async def edit(
    import_id: uuid.UUID, payload: TagEdit, operator: PlatformAdmin, settings: SettingsDep
) -> dict[str, Any]:
    """A reviewer fixes a tag; the vocabulary still applies.

    A free-text correction would reintroduce the four spellings of "sale" the
    closed vocabulary exists to prevent, so a value off the list is refused
    with the list in the message rather than quietly stored.
    """
    del operator
    with owner_session(settings) as session:
        row = session.get(LibraryImport, import_id)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Not Found")

        for field, allowed in (
            ("email_type", library_tags.EMAIL_TYPES),
            ("industry", library_tags.INDUSTRIES),
            ("layout_pattern", library_tags.LAYOUT_PATTERNS),
        ):
            given = getattr(payload, field)
            if given is None:
                continue
            value = library_tags.nearest(given, allowed)
            if not value:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"{field} must be one of: {', '.join(allowed)}",
                )
            setattr(row, field, value)

        if payload.why_it_works is not None:
            row.why_it_works = payload.why_it_works
        if payload.source_brand is not None:
            row.source_brand = payload.source_brand
        session.flush()
        answer = _row(row)
        session.commit()
    return answer


def _slug_for(row: LibraryImport, taken: set[str]) -> str:
    """A readable, stable slug: the brand, what it is, and a short id."""
    brand = re.sub(r"[^a-z0-9]+", "-", (row.source_brand or "reference").lower()).strip("-")
    kind = row.email_type or "email"
    base = f"{brand}-{kind}"[:60].strip("-")
    slug = base
    if slug in taken:
        slug = f"{base}-{row.id.hex[:6]}"
    return slug


@router.post("/imports/{import_id}/approve", summary="Put this reference in the library")
async def approve(
    import_id: uuid.UUID, operator: PlatformAdmin, settings: SettingsDep
) -> dict[str, Any]:
    """Only a reference with a working spec enters the library.

    `consent` stays false. These are other brands' emails, and whether design
    research is the same footing as a merchant permitting their own email to
    be shown elsewhere is a question for a person — see the library plan.
    """
    del operator
    with owner_session(settings) as session:
        row = session.get(LibraryImport, import_id)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Not Found")
        if row.status is not ImportStatus.READY:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail=f"this import is {row.status.value}, so there is nothing to approve",
            )

        from sendox_api.design.spec import EmailSpec

        try:
            EmailSpec.model_validate(row.spec)
        except Exception as exc:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    "the derived specification does not validate, so the design agent "
                    f"could never build from it: {str(exc)[:200]}"
                ),
            ) from exc
        if not row.email_type or not row.industry:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="set the email type and the industry before approving",
            )

        taken = {slug for (slug,) in session.execute(select(EmailTemplate.slug)).all()}
        slug = _slug_for(row, taken)
        templates.upsert(
            session,
            slug,
            {
                "name": (row.subject or slug)[:120],
                "kind": "reference",
                "goal": row.why_it_works[:400],
                "notes": "; ".join(row.structure)[:2000],
                "structure": row.structure,
                "image_url": f"/admin/library/imports/{row.id}/shot/wide",
                "industry": row.industry,
                "email_type": row.email_type,
                "layout_pattern": row.layout_pattern,
                "why_it_works": row.why_it_works,
                "source_brand": row.source_brand,
                "provenance": "imported",
                "consent": False,
                "spec": row.spec,
            },
        )
        row.status = ImportStatus.APPROVED
        row.approved_slug = slug
        session.flush()
        answer = _row(row)
        session.commit()
    return answer


@router.post("/imports/{import_id}/reject", summary="Throw this one away")
async def reject(
    import_id: uuid.UUID, operator: PlatformAdmin, settings: SettingsDep
) -> dict[str, Any]:
    del operator
    with owner_session(settings) as session:
        row = session.get(LibraryImport, import_id)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Not Found")
        row.status = ImportStatus.REJECTED
        # The raw upload goes now rather than at some retention boundary: a
        # rejected import is one nobody will look at again.
        if row.inbox_key:
            asset_store.delete(settings, row.inbox_key)
            row.inbox_key = ""
        session.flush()
        answer = _row(row)
        session.commit()
    return answer


@router.post("/imports/{import_id}/retry", summary="Process it again")
async def retry(
    import_id: uuid.UUID, operator: PlatformAdmin, settings: SettingsDep
) -> dict[str, Any]:
    del operator
    from sendox_api.tasks import import_library_file

    with owner_session(settings) as session:
        row = session.get(LibraryImport, import_id)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Not Found")
        if not row.inbox_key:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail="the raw upload is gone, so this cannot be processed again",
            )
        row.status = ImportStatus.UPLOADED
        row.failure = ""
        session.flush()
        answer = _row(row)
        session.commit()
    import_library_file.delay(str(import_id))
    return answer


@router.get("/overview", summary="What the library holds, and where the gaps are")
async def overview(operator: PlatformAdmin, settings: SettingsDep) -> dict[str, Any]:
    """Counts per type and per industry, including the empty ones.

    The zeroes are the point. "We have no launch emails" is the finding, and a
    table of only what exists cannot show it.
    """
    del operator
    with owner_session(settings) as session:
        by_type = dict(
            session.execute(
                select(EmailTemplate.email_type, func.count())
                .where(EmailTemplate.kind == "reference")
                .group_by(EmailTemplate.email_type)
            ).all()
        )
        by_industry = dict(
            session.execute(
                select(EmailTemplate.industry, func.count())
                .where(EmailTemplate.kind == "reference")
                .group_by(EmailTemplate.industry)
            ).all()
        )
        total = int(
            session.execute(
                select(func.count())
                .select_from(EmailTemplate)
                .where(EmailTemplate.kind == "reference")
            ).scalar()
            or 0
        )
        with_spec = int(
            session.execute(
                select(func.count())
                .select_from(EmailTemplate)
                .where(EmailTemplate.kind == "reference", EmailTemplate.spec != {})
            ).scalar()
            or 0
        )
    return {
        "total": total,
        "with_spec": with_spec,
        "email_type": {name: int(by_type.get(name, 0)) for name in library_tags.EMAIL_TYPES},
        "industry": {name: int(by_industry.get(name, 0)) for name in library_tags.INDUSTRIES},
        "untagged": {
            "email_type": int(by_type.get("", 0)),
            "industry": int(by_industry.get("", 0)),
        },
    }


__all__ = ["router"]
