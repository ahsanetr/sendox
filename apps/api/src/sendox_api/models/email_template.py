"""Campaign archetypes, shared by every workspace.

**This table is deliberately not tenant-scoped, and that needs justifying,**
because every other table holding content is. The rule this project enforces
is that a brand's data is invisible to every other brand. A template is not a
brand's data: it is written by us, identical for everyone, and carries no
customer, catalogue or campaign information. Scoping it per tenant would mean
copying the same rows into every workspace and then keeping them in step.

So it sits with `tenants` and `users` as a globally-scoped table, and it is
the only one of those that is *content*. Two consequences follow and both are
enforced rather than hoped for:

- The application role is granted `SELECT` and nothing else. A tenant session
  cannot write here even if a future endpoint tries; the grant is the
  backstop, not the router.
- Nothing in a template is derived from a workspace. If a future feature wants
  "templates this brand saved", that is a different, tenant-scoped table that
  references this one.

**They are inspiration, not machinery.** A template says what kind of email
this is, when it is worth sending, how it is usually built, and what commonly
goes wrong with it. It does not get rendered or sent. The Design Agent's three
layouts are what actually produce email; `layout_id` is the pointer from an
idea to the layout that would suit it, so a merchant who likes an archetype
can see it built rather than only described.
"""

from typing import Any

from sqlalchemy import Boolean, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sendox_api.models.base import Base, Timestamps, UUIDPrimaryKey


class EmailTemplate(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "email_templates"

    # Stable, human-readable, and the thing a URL would carry.
    slug: Mapped[str] = mapped_column(String(80), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)

    # What the email is for, in the merchant's words rather than ours.
    goal: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # When it is worth sending, and when it is not.
    when_to_use: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # The failure mode. Every archetype has one, and naming it is most of the
    # value of writing these down.
    pitfall: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # Which of the Design Agent's layouts would build this.
    layout_id: Mapped[str] = mapped_column(String(40), nullable=False, default="announcement")

    # Subject lines in this shape — examples, not copy to reuse verbatim.
    subject_examples: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    # The blocks in reading order: "Why now", "The product", "One link".
    structure: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)

    # Ordering in the library. Lower first; ties fall back to name.
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=100)

    # "archetype" — a kind of email, written by us, describing when it works.
    # "reference" — a real design, exported as an image, setting the bar for
    # what the Design Agent should be capable of producing.
    #
    # They are one table because they answer the same question from two
    # directions, and the Design Agent reads both: the archetype says what
    # this email is *for*, the reference shows what good looks like.
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="archetype")

    # A full-size export of the design. Served from the web app's public
    # directory today, which means the images ship with the frontend and come
    # off a CDN; the column is a URL rather than a path so that moving them to
    # object storage later changes nothing but the value.
    image_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # What a designer would point at: the patterns in it worth reusing.
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # What this email is, in four words a selection query can use. None of
    # this was a column until December 2026, and the cost of that was not
    # abstract: the library could not be counted by industry or by type, so
    # "26 references covering common e-commerce email types" stood in the SRS
    # for weeks when the truth was 14 references, one industry, and eight of
    # them sale emails.
    #
    # Empty means "not tagged yet", which for a library entry is the same
    # thing as deliberately blank, so these are empty strings rather than
    # nulls and no reader has to handle both.
    industry: Mapped[str] = mapped_column(String(60), nullable=False, default="")
    email_type: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    # Coarser than `layout_id` and about shape rather than implementation:
    # hero-led, grid-led, letter, single-product, editorial, code-box.
    layout_pattern: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    # The sentence the agent is actually shown. The difference between "here
    # is a picture" and "here is what to take from it".
    why_it_works: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # "curated" — we chose it. "merchant" — somebody approved one we made.
    # "imported" — uploaded through the import flow.
    #
    # Kept apart so our own output can be capped as a fraction of any
    # moodboard. Without this the learning loop feeds on itself and the
    # agent converges on its own habits with nothing to show it happening.
    provenance: Mapped[str] = mapped_column(String(20), nullable=False, default="curated")

    # Whose email it is. This is what keeps a brand's own emails out of its
    # own moodboard: six of the fourteen references are Louvera's, so an
    # email designed for Louvera is otherwise inspired by Louvera, and the
    # anti-copy check is the only thing between that and repetition.
    source_brand: Mapped[str] = mapped_column(String(120), nullable=False, default="")

    # The design as a buildable `EmailSpec`, for a reference that has one.
    #
    # Six of the first fourteen references had specs and they lived in
    # `design/references.py` — in code, which meant a reference could only
    # gain one by somebody writing Python. The other eight reached moodboards
    # as a picture and a paragraph, so the blending mechanism drew on six
    # candidates rather than fourteen. An imported reference arrives with a
    # spec or does not arrive, and this is where it goes.
    spec: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    # Whether this may be shown to other workspaces. False by default,
    # including for everything we curated: a merchant's email is their design
    # and their offer, and showing it to someone else is a licence question
    # rather than a feature flag.
    consent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    def __repr__(self) -> str:
        return f"<EmailTemplate {self.slug}>"
