"""What the model was given and what it said, per import.

`prompt_logs` could not be used for this: it is tenant-scoped, and an operator
importing a reference is not acting for any workspace. Writing library work
into some arbitrary merchant's audit trail would be wrong twice over — their
log would carry work they did not ask for, and ours would be scattered across
whichever tenant happened to be first in the table.

So this is the same idea, kept global and operator-only. It exists for one
job: when a derivation comes back wrong — a spec that will not compile, a tag
that is nonsense, a `why_it_works` that is a recipe — the review card can show
exactly what the model was shown and exactly what it replied, instead of
leaving a person to guess from the result.

The screenshots are not stored here. They are what the call was *about*, they
are already on the import row, and a log row holding a base64 megabyte is a
log row nobody opens twice.
"""

from __future__ import annotations

import uuid

from sqlalchemy import ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from sendox_api.models.base import Base, Timestamps, UUIDPrimaryKey


class LibraryImportLog(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "library_import_logs"

    import_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("library_imports.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # "derive" or "compare" — which of the two calls this was.
    stage: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    model: Mapped[str] = mapped_column(String(128), nullable=False, default="")

    # Both halves of what was sent. The system prompt is the part that carries
    # the rules — the block vocabulary, the principle-not-recipe instruction —
    # and a reply that ignored a rule is only diagnosable beside it.
    system: Mapped[str] = mapped_column(Text, nullable=False, default="")
    prompt: Mapped[str] = mapped_column(Text, nullable=False, default="")
    response: Mapped[str] = mapped_column(Text, nullable=False, default="")

    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Set when the call failed or its reply could not be read. A row is
    # written either way: "the model was never asked" and "the model answered
    # nonsense" are different problems and look identical if only successes
    # are logged.
    error: Mapped[str] = mapped_column(Text, nullable=False, default="")

    def __repr__(self) -> str:
        return f"<LibraryImportLog {self.stage} {self.model}>"
