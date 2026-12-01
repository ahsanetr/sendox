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

from sqlalchemy import Integer, String, Text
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

    def __repr__(self) -> str:
        return f"<EmailTemplate {self.slug}>"
