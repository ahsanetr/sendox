"""One uploaded email on its way to becoming a reference.

A row per file, not a folder of artefacts, because the operator needs to see
what happened to each one: which files are still processing, which are ready
to look at, which failed and why. A folder cannot say "this one is a duplicate
of `louvera-farsdag`" or "this is one big image with no structure to learn
from".

**Not tenant-scoped.** The library is global and operator-managed, like
`email_templates` — references are shown to every workspace's moodboards, so
an import belongs to the library rather than to a merchant. Access control is
the operator route, not row-level security.

**The uploaded filename is never stored.** The operator's own exports are
named after the account they were exported from, so the filenames carry a
personal address. The row is identified by what the email *is* — the brand it
came from and the subject it carried — and the stored object is named after
this row's id.
"""

from __future__ import annotations

import enum
import uuid
from typing import Any

from sqlalchemy import Boolean, Enum, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sendox_api.models.base import Base, Timestamps, UUIDPrimaryKey


class ImportKind(enum.StrEnum):
    """What was uploaded. The processing path differs by kind."""

    EML = "eml"
    IMAGE = "image"
    PDF = "pdf"


class ImportStatus(enum.StrEnum):
    UPLOADED = "uploaded"
    PROCESSING = "processing"
    # Derived, rendered and compared: waiting for a person.
    READY = "ready"
    FAILED = "failed"
    APPROVED = "approved"
    REJECTED = "rejected"


class LibraryImport(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "library_imports"

    kind: Mapped[ImportKind] = mapped_column(
        Enum(ImportKind, name="import_kind", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
    )
    status: Mapped[ImportStatus] = mapped_column(
        Enum(ImportStatus, name="import_status", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
        default=ImportStatus.UPLOADED,
        index=True,
    )

    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # One optional line from whoever uploaded it. The only thing a person is
    # asked for: they do not label emails.
    source_note: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # Where the raw upload sits, under `library-inbox/`, private and
    # short-retention. Kept until the reference is approved or rejected so a
    # failed derivation can be retried without asking for the file again.
    inbox_key: Mapped[str] = mapped_column(String(300), nullable=False, default="")

    # The email as we will show it: our own screenshots, under `library/`.
    shot_wide_key: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    shot_narrow_key: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    # What the file was, before anything had read it. A queue of rows that
    # all say "image" and "(unread)" cannot be told apart, and the first
    # production batch was thirty-five of those.
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # A thumbnail of the upload itself, made at accept time, so a row has a
    # face before the model has looked at it. Only for pictures: an `.eml` is
    # not an image until it has been cleaned and photographed.
    shot_thumb_key: Mapped[str] = mapped_column(String(300), nullable=False, default="")

    # sha256 of the raw upload. The same file submitted twice is one
    # reference, and a double-click on an upload button should not cost two
    # vision calls. (The first production batch had no duplicates — thirty-five
    # distinct files — but it was one POST of 79MB, which is its own problem.)
    digest: Mapped[str] = mapped_column(String(64), nullable=False, default="", index=True)

    # Our render of the derived spec, photographed. The review card puts it
    # beside the original, which is the only way a reviewer can see what the
    # description actually captured — the comparison verdict is a sentence
    # about two pictures, and one of them has to be visible.
    shot_ours_key: Mapped[str] = mapped_column(String(300), nullable=False, default="")

    # Cleaned HTML only — recipient stripped, pixels removed, tracking links
    # turned into inert text, images rehosted. The original is never stored.
    cleaned_html: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # The subject, for pairing a screenshot with the `.eml` of the same email.
    # Addresses are stripped from it before it is written.
    subject: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    paired_with: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("library_imports.id", ondelete="SET NULL"), nullable=True
    )

    # What the model made of it. `spec` is an EmailSpec; it has to compile
    # before this row can be approved.
    spec: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    structure: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)

    # Inferred, and editable in review. Never shown to the design agent as
    # instructions — they exist so a moodboard can be varied and so gaps can
    # be counted.
    industry: Mapped[str] = mapped_column(String(60), nullable=False, default="")
    email_type: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    layout_pattern: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    why_it_works: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source_brand: Mapped[str] = mapped_column(String(120), nullable=False, default="")

    # A GIF shows its first frame in Outlook, so that is what we capture — and
    # the reference says it was animated, because a design that depends on
    # motion is a different thing to borrow from.
    animated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # `[{"code": "one_big_image", "detail": "..."}]`. Reasons for a person to
    # look harder, not reasons to refuse.
    flags: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)

    # What the comparison said: the derived spec rendered beside the original.
    compare_verdict: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    compare_note: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # Why it could not be processed, in words a person can act on.
    failure: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # The library row this became, once approved.
    approved_slug: Mapped[str] = mapped_column(String(80), nullable=False, default="")

    def __repr__(self) -> str:
        return f"<LibraryImport {self.id} {self.kind.value} {self.status.value}>"
