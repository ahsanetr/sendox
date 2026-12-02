"""The operator's view of the whole installation.

**This does not bypass tenant isolation, it iterates it.** Every tenant-scoped
table carries a FORCE'd row-level security policy, and FORCE means the table
owner is bound by it too — an operator session sees `tenants` and
`email_templates`, which carry no policy, and zero contacts, zero
memberships, zero of anything belonging to a workspace.

That is load-bearing, not an obstacle to work around. The dashboard opens a
tenant session per workspace to count what is inside it, which costs one
round trip each and means the numbers an operator reads came through exactly
the same gate a merchant's own requests do. A query that read across tenants
would be a second way to reach that data, and the first time the two
disagreed the policy would be the one that was wrong.

The cost is linear in workspaces. At the size this will ever be that is
nothing, and when it stops being nothing the answer is a counters table
maintained by the writes, not an operator query that skips the policy.
"""

import uuid
from dataclasses import dataclass

import structlog
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sendox_api.config import Settings
from sendox_api.db import tenant_session
from sendox_api.models import (
    Contact,
    EmailRender,
    Membership,
    Message,
    Product,
    Send,
    Tenant,
    TrackingEvent,
    User,
)

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class TenantSummary:
    id: uuid.UUID
    name: str
    slug: str
    sandbox: bool
    source_url: str | None
    created_at: str
    owners: list[str]
    contacts: int
    products: int
    messages: int
    renders: int
    sends: int
    tracking_events: int

    @property
    def total_rows(self) -> int:
        return (
            self.contacts
            + self.products
            + self.messages
            + self.renders
            + self.sends
            + self.tracking_events
        )


def _count(session: Session, model: type) -> int:
    return session.scalar(select(func.count()).select_from(model)) or 0


def tenants(settings: Settings, session: Session) -> list[TenantSummary]:
    """Every workspace on this installation, newest first.

    `session` must be able to read `tenants`, which any session can — it is
    the tenancy root and carries no policy. Everything else is counted from
    inside the workspace it belongs to.
    """
    rows = list(session.scalars(select(Tenant).order_by(Tenant.created_at.desc())))
    summaries: list[TenantSummary] = []

    for tenant in rows:
        with tenant_session(settings, tenant.id) as scoped:
            owners = [
                email
                for (email,) in scoped.execute(
                    select(User.email)
                    .join(Membership, Membership.user_id == User.id)
                    .where(Membership.tenant_id == tenant.id)
                    .order_by(User.email)
                )
            ]
            summaries.append(
                TenantSummary(
                    id=tenant.id,
                    name=tenant.name,
                    slug=tenant.slug,
                    sandbox=tenant.sandbox,
                    source_url=tenant.source_url,
                    created_at=tenant.created_at.isoformat(),
                    owners=owners,
                    contacts=_count(scoped, Contact),
                    products=_count(scoped, Product),
                    messages=_count(scoped, Message),
                    renders=_count(scoped, EmailRender),
                    sends=_count(scoped, Send),
                    tracking_events=_count(scoped, TrackingEvent),
                )
            )

    return summaries


def delete_tenant(session: Session, tenant_id: uuid.UUID, *, actor_email: str) -> str:
    """Remove a workspace and everything in it. Returns its name.

    The operator path has no slug to type, unlike the owner's. An operator
    deleting somebody else's workspace is already a deliberate, logged act,
    and a confirmation box in an admin tool is theatre — the person clicking
    it is the person who wrote the ticket.

    No audit row: the audit log is tenant-scoped and about to be cascaded
    away with everything else. The application log is where this belongs, and
    it is written at warning so it survives a default log level.
    """
    tenant = session.get(Tenant, tenant_id)
    if tenant is None:
        raise LookupError("no such workspace")

    name = tenant.name
    log.warning(
        "admin.tenant_deleted",
        tenant=str(tenant_id),
        slug=tenant.slug,
        name=name,
        sandbox=tenant.sandbox,
        actor=actor_email,
    )
    # Deliberately not `session.delete(tenant)`. The cascade was always
    # complete in Postgres and touched nothing else, so a deleted workspace
    # kept its Chroma collection, its images and its Redis keys — which is
    # how production reached 154 orphaned collections against 5 live ones.
    #
    # The purge runs as a task because it spans four systems, and the row has
    # to be the last thing to go: the Celery task ids and the derived image
    # names live on rows, and once those are gone the data they point at is
    # unreachable rather than deleted.
    _purge_now(tenant_id)
    return name


def _purge_now(tenant_id: uuid.UUID) -> None:
    """Purge in-request rather than through the queue.

    The endpoint answers `{"deleted": true}`, and an operator reading that is
    entitled to find the workspace gone — enqueueing left the row in place
    until a worker picked it up, so the list still showed it. A test caught
    exactly that.

    In-request is affordable here: one Chroma collection, a prefix of a few
    objects, two Redis keys and one cascading row. The task
    (`sendox.purge_workspace`) stays for the paths where latency does matter —
    the scheduled purge after the soft-delete window, where nobody is waiting.
    """
    from sendox_api.config import get_settings
    from sendox_api.services import purge

    purge.purge(get_settings(), tenant_id)
