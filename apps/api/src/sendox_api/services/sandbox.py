"""Running every agent against a brand that never signed up.

The point is to watch the chain work — catalogue, voice, copy, design,
validation — on a brand with a real vocabulary and a real price list, because
that is the only input on which the agents are worth judging. A seeded fixture
tells you the code runs; it tells you nothing about whether the writing sounds
like anybody.

**Progress is derived, never stored.** There is no status column and no state
machine. A stage is done when the thing it produces exists: pages in the
table, an analysis row, a draft, a render, a validation. That cannot drift
from reality the way a status column drifts the moment a worker dies between
writing the row and updating the status — and a resumed run simply skips what
is already there.

The one thing this module never does is send. That guard lives in
`sender.plan`, on the tenant's `sandbox` flag, so it holds for every caller
rather than only for this one.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sendox_api.models import (
    BrandAnalysis,
    BrandPage,
    EmailRender,
    Message,
    Product,
    Tenant,
    Validation,
)

# In the order they run. The name is what a person reads while waiting, so it
# says what is happening rather than which module is executing.
_VERDICT_WORDS = {
    "clean": "nothing found",
    "review": "needs a look",
    "blocked": "needs fixing",
    "incomplete": "partly checked",
}

STAGE_ORDER = (
    ("catalogue", "Reading the products"),
    ("pages", "Reading the website"),
    ("analysis", "Working out how it sounds"),
    ("draft", "Writing a first email"),
    ("render", "Building the email"),
    ("validation", "Checking every claim"),
)


@dataclass(frozen=True)
class Stage:
    key: str
    label: str
    done: bool
    detail: str


@dataclass(frozen=True)
class Progress:
    stages: list[Stage]
    message_id: uuid.UUID | None

    @property
    def finished(self) -> bool:
        return all(stage.done for stage in self.stages)

    @property
    def done_count(self) -> int:
        return sum(1 for stage in self.stages if stage.done)


def _count(session: Session, model: type) -> int:
    return session.scalar(select(func.count()).select_from(model)) or 0


def progress(session: Session, tenant_id: uuid.UUID) -> Progress:
    """What has been produced so far, read straight off the tables."""
    products = _count(session, Product)
    pages = _count(session, BrandPage)
    analyses = _count(session, BrandAnalysis)

    message = session.scalars(select(Message).order_by(Message.created_at.desc()).limit(1)).first()
    render = validation = None
    if message is not None:
        render = session.scalars(
            select(EmailRender)
            .where(EmailRender.message_id == message.id)
            .order_by(EmailRender.created_at.desc())
            .limit(1)
        ).first()
        validation = session.scalars(
            select(Validation)
            .where(Validation.message_id == message.id)
            .order_by(Validation.created_at.desc())
            .limit(1)
        ).first()

    detail = {
        "catalogue": f"{products} products" if products else "no public catalogue",
        "pages": f"{pages} pages read" if pages else "",
        "analysis": "voice and audience worked out" if analyses else "",
        "draft": (message.subject_variants[0][:60] if message and message.subject_variants else ""),
        # In words a shop owner would use. Which layout it was and the
        # verdict's internal name are on the email itself, for whoever wants them.
        "render": ("designed in the brand's style" if render else ""),
        "validation": (
            f"{_VERDICT_WORDS.get(validation.verdict.value, 'checked')}, "
            f"{round(validation.confidence * 100)}% confidence"
            if validation
            else ""
        ),
    }
    done = {
        # A brand with no public catalogue is not a failed stage — plenty of
        # shops are not on Shopify, and the Design Agent already handles an
        # empty catalogue by choosing a layout that needs no products. The
        # stage counts as done once the attempt has been made, which is what
        # `pages` existing tells us.
        "catalogue": products > 0 or pages > 0,
        "pages": pages > 0,
        "analysis": analyses > 0,
        "draft": message is not None,
        "render": render is not None,
        "validation": validation is not None,
    }

    return Progress(
        stages=[
            Stage(key=key, label=label, done=done[key], detail=detail[key])
            for key, label in STAGE_ORDER
        ],
        message_id=message.id if message else None,
    )


def is_sandbox(session: Session, tenant_id: uuid.UUID) -> bool:
    tenant = session.get(Tenant, tenant_id)
    return bool(tenant and tenant.sandbox)


# What the agent is asked to write about. Deliberately generic: the interesting
# question is whether it finds the brand's own voice and its own products from
# the knowledge base, not whether it can follow a detailed brief.
DEFAULT_BRIEF = (
    "Write a campaign this brand could plausibly send next week, to people who "
    "have bought before. Use the brand's own voice and only products in its "
    "catalogue."
)
