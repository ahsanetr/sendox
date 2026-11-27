"""Opens, clicks, and the tokens that make them attributable (scope M17).

Four problems, and the shape of this module is the answer to each of them.

**A mail client has no session.** Gmail fetches the pixel from its own
datacentre with no cookie, no header and no login, and every tenant-scoped
table in this database is under FORCE'd row-level security. So the token
carries the workspace as well as the send, and an HMAC over both is what makes
that claim trustworthy without a credential. The endpoint signs nothing,
trusts nothing, and opens a tenant session only for a workspace the signature
proves. A forged token is 2^80 work and buys one fabricated open on a campaign
the forger would already have to know about.

**A redirect that takes its target from the request is an open redirect.** On
an authenticated sending domain that is a phishing page carrying the brand's
own DKIM signature, which is precisely the asset M16 exists to protect. The
click URL therefore carries a small integer, and `tracked_links` turns it into
a URL. There is no request that can aim the redirect anywhere a merchant did
not type into their own email.

**Nothing here may fail a mail client.** The pixel returns its GIF with a 200
whether the token is good, the workspace is gone, or Postgres is down. A
broken-image icon in a customer's inbox is worse than a lost open, and a wall
of 500s to Gmail's proxy is a deliverability signal in its own right.

**An open is not a person.** Apple's Mail Privacy Protection fetches every
image on delivery; so do Gmail's proxy, Outlook's SafeLinks scanner and every
corporate mail filter. Those fetches are recorded — they are evidence the mail
arrived — but flagged `machine`, so the rollup can report people separately.
An open rate that silently includes proxy prefetches is the most common lie in
email analytics, and it inflates by a factor that varies with the audience's
choice of mail client, which makes it worse than no number at all.
"""

import hmac
import ipaddress
import re
import uuid
from base64 import urlsafe_b64decode, urlsafe_b64encode
from dataclasses import dataclass
from hashlib import sha256

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sendox_api.config import Settings
from sendox_api.models.email_render import EmailRender
from sendox_api.models.send import Send, SendStatus
from sendox_api.models.tracking import EventKind, TrackedLink, TrackingEvent
from sendox_api.services.email_layouts import UNSUBSCRIBE_PLACEHOLDER

# 80 bits of signature. The thing being protected is the right to assert "this
# subscriber opened this email", so the bar is "not forgeable", not "not
# brute-forceable by a state actor" — and every byte here is a byte in a URL
# that some client will wrap at 72 columns.
SIGNATURE_BYTES = 10

# The smallest valid GIF: 1x1, one transparent pixel, 43 bytes. Inlined rather
# than read from disk so that serving it cannot depend on a filesystem.
PIXEL_GIF = urlsafe_b64decode(b"R0lGODlhAQABAIAAAAAAAP___yH5BAEAAAAALAAAAAABAAEAAAIBRAA7")

# Paths. Short because they appear in every link of every email.
OPEN_PATH = "/t/o"
CLICK_PATH = "/t/c"

# `<a href="...">label</a>` in MJML's output. A general-purpose HTML parser
# would be the right tool for arbitrary input; this input is generated two
# modules upstream by MJML, which emits double-quoted attributes, so a targeted
# pattern is predictable here and a parse-and-reserialise round trip is a much
# larger risk to the rendering than the pattern is.
ANCHOR = re.compile(r'(<a\b[^>]*?\bhref=")([^"]*)("[^>]*>)(.*?)(</a>)', re.IGNORECASE | re.DOTALL)
TAGS = re.compile(r"<[^>]+>")
WHITESPACE = re.compile(r"\s+")

# Substrings that identify a fetch by a proxy, scanner or privacy relay rather
# than by a person looking at the message. Matched case-insensitively against
# the user agent. Deliberately conservative: a false `machine` hides a real
# person's open, so only agents that are unambiguously infrastructure are here.
MACHINE_AGENTS = (
    "googleimageproxy",  # Gmail, every image, on delivery
    "yahoomailproxy",
    "proofpoint",
    "barracuda",
    "mimecast",
    "symantec",
    "microsoft office",  # Outlook's own prefetch, not the reading pane
    "ms-office",
    "bingpreview",
    "safelinks",  # Outlook ATP following links before the user does
    "slackbot",
    "whatsapp",
    "telegrambot",
    "discordbot",
    "facebookexternalhit",
    "curl/",
    "wget/",
    "python-requests",
    "go-http-client",
    "headlesschrome",
)

# How much of an address is kept. A marketing tool has no business holding a
# subscriber's exact IP, and the network is all that is ever useful anyway —
# it tells a datacentre proxy from a domestic line, which is the only question
# the data gets asked.
V4_PREFIX = 24
V6_PREFIX = 48


def enabled(settings: Settings) -> bool:
    return settings.tracking_enabled


def _key(settings: Settings) -> bytes:
    """A signing key separate from everything else derived from the master.

    Distinct `info` from credential encryption, so a tracking token can never
    be mistaken for — or used to probe — a Shopify token's key.
    """
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=b"sendox-tracking-token-v1",
    ).derive(settings.encryption_key.encode())


def sign(settings: Settings, tenant_id: uuid.UUID, send_id: uuid.UUID) -> str:
    """A URL-safe token naming one send inside one workspace."""
    payload = tenant_id.bytes + send_id.bytes
    mac = hmac.new(_key(settings), payload, sha256).digest()[:SIGNATURE_BYTES]
    return urlsafe_b64encode(payload + mac).decode().rstrip("=")


def verify(settings: Settings, token: str) -> tuple[uuid.UUID, uuid.UUID] | None:
    """`(tenant_id, send_id)`, or None for anything that does not verify.

    One return value for every kind of failure — wrong length, bad padding,
    bad signature — because the caller's response is identical in each case
    and a caller that distinguishes them is a caller that can be asked which
    tokens are nearly right.
    """
    want = 32 + SIGNATURE_BYTES
    try:
        raw = urlsafe_b64decode(token + "=" * (-len(token) % 4))
    except ValueError:
        # binascii.Error for bad padding or an illegal character, and
        # UnicodeEncodeError for a non-ASCII path segment. Both are ValueError.
        return None
    if len(raw) != want:
        return None
    payload, mac = raw[:32], raw[32:]
    expected = hmac.new(_key(settings), payload, sha256).digest()[:SIGNATURE_BYTES]
    if not hmac.compare_digest(mac, expected):
        return None
    return uuid.UUID(bytes=payload[:16]), uuid.UUID(bytes=payload[16:])


def trackable(url: str) -> bool:
    """Whether a link in an email should be rewritten.

    Only http(s): a rewritten `mailto:` is a dead link, and a rewritten
    fragment is a redirect to nowhere.

    The unsubscribe link is never rewritten. RFC 8058 one-click requires the
    target be directly actionable, and putting the one link a recipient uses
    when they are already annoyed behind a redirect that can fail is how a
    sender collects spam complaints instead of unsubscribes.
    """
    candidate = url.strip()
    if candidate == UNSUBSCRIBE_PLACEHOLDER or "unsubscribe" in candidate.lower():
        return False
    lowered = candidate.lower()
    return lowered.startswith("http://") or lowered.startswith("https://")


def _label_of(inner_html: str) -> str:
    """The anchor's visible text, so a report can say "Shop the sale"."""
    return WHITESPACE.sub(" ", TAGS.sub(" ", inner_html)).strip()[:200]


def links_in(html: str) -> list[tuple[str, str]]:
    """`(url, label)` for each distinct trackable link, in document order.

    De-duplicated by URL: a product card links its image and its "View" text
    at the same page, and a merchant asking which products drew clicks is not
    helped by seeing each one twice. Which *element* was clicked is a question
    for a heatmap, not for this table.
    """
    seen: dict[str, str] = {}
    for match in ANCHOR.finditer(html):
        url = match.group(2).strip()
        if not trackable(url) or url in seen:
            continue
        seen[url] = _label_of(match.group(4))
    return list(seen.items())


def ensure_links(session: Session, render: EmailRender) -> list[TrackedLink]:
    """The `TrackedLink` rows for a render, creating them on first use.

    Called when a run is created rather than when a render is made: drafts are
    re-rendered on every edit, and most of those renders are never sent.

    Idempotent. A second run of the same render reuses the same positions,
    which is what keeps a click URL in an email sent last week resolving to
    the same destination today.
    """
    existing = list(
        session.scalars(
            select(TrackedLink)
            .where(TrackedLink.render_id == render.id)
            .order_by(TrackedLink.position)
        )
    )
    if existing:
        return existing

    rows = [
        TrackedLink(
            tenant_id=render.tenant_id,
            render_id=render.id,
            position=index,
            url=url,
            label=label,
        )
        for index, (url, label) in enumerate(links_in(render.html))
    ]
    session.add_all(rows)
    session.flush()
    return rows


def pixel_tag(settings: Settings, token: str) -> str:
    """The open beacon.

    `display:block` and `border:0` because Outlook and some webmail clients
    give a bare `<img>` its own line box and a border; a 1x1 that adds three
    pixels of whitespace to the bottom of every email is a layout bug nobody
    thinks to look for. `alt=""` keeps it out of a screen reader.
    """
    src = f"{settings.tracking_origin}{OPEN_PATH}/{token}.gif"
    return (
        f'<img src="{src}" width="1" height="1" alt="" '
        'style="display:block;border:0;width:1px;height:1px;overflow:hidden" />'
    )


def personalise(
    settings: Settings,
    html: str,
    *,
    token: str,
    links: list[TrackedLink],
) -> str:
    """One recipient's copy of the HTML: their links, their pixel.

    Done per recipient at dispatch rather than once per run, because the whole
    point is that the token identifies a subscriber. It is a string pass over
    roughly 30KB, which is nothing beside the SES round trip it precedes.

    A link with no row — added to the HTML after the rows were written, which
    should not happen while the run pins its render — is left exactly as it is.
    An untracked click is a missing statistic; a mangled href is a customer
    who cannot reach the product.
    """
    if not enabled(settings):
        return html

    by_url = {link.url: link for link in links}
    base = settings.tracking_origin

    def replace(match: re.Match[str]) -> str:
        url = match.group(2).strip()
        link = by_url.get(url)
        if link is None or not trackable(url):
            return match.group(0)
        tracked = f"{base}{CLICK_PATH}/{token}/{link.position}"
        return f"{match.group(1)}{tracked}{match.group(3)}{match.group(4)}{match.group(5)}"

    rewritten = ANCHOR.sub(replace, html)

    tag = pixel_tag(settings, token)
    lowered = rewritten.lower()
    index = lowered.rfind("</body>")
    if index == -1:
        return rewritten + tag
    return rewritten[:index] + tag + rewritten[index:]


def is_machine(user_agent: str) -> bool:
    agent = user_agent.lower()
    return any(needle in agent for needle in MACHINE_AGENTS)


def client_network(raw: str | None) -> str:
    """The subscriber's network, never their address.

    Returns "" for anything unparseable rather than storing a client-supplied
    string: this value comes from a header a caller controls, and the one thing
    it must never be is a free text field in the database.
    """
    if not raw:
        return ""
    # X-Forwarded-For is a list; the left-most entry is the client as the first
    # proxy saw it.
    first = raw.split(",")[0].strip()
    try:
        address = ipaddress.ip_address(first)
    except ValueError:
        return ""
    prefix = V4_PREFIX if address.version == 4 else V6_PREFIX
    network = ipaddress.ip_network(f"{address}/{prefix}", strict=False)
    return str(network)


def record(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    send_id: uuid.UUID,
    kind: EventKind,
    link_id: uuid.UUID | None = None,
    user_agent: str = "",
    client_ip: str | None = None,
) -> TrackingEvent:
    """Append one event. No deduplication — see the model's docstring."""
    event = TrackingEvent(
        tenant_id=tenant_id,
        send_id=send_id,
        kind=kind,
        link_id=link_id,
        machine=is_machine(user_agent),
        user_agent=user_agent[:512],
        client_network=client_network(client_ip),
    )
    session.add(event)
    session.flush()
    return event


def link_at(session: Session, render_id: uuid.UUID, position: int) -> TrackedLink | None:
    return session.scalars(
        select(TrackedLink).where(
            TrackedLink.render_id == render_id, TrackedLink.position == position
        )
    ).one_or_none()


@dataclass(frozen=True)
class LinkReport:
    """One destination and how many people went to it."""

    position: int
    url: str
    label: str
    clicks: int
    people: int


@dataclass(frozen=True)
class Engagement:
    """What a run's recipients did, counted honestly.

    `opens` and `openers` are human-attributed; `machine_opens` is the proxy
    and scanner traffic, reported as its own number rather than folded in or
    thrown away. Folding it in inflates the rate by a factor that depends on
    the audience's choice of mail client, which makes the number worse than
    useless — it varies between two identical campaigns. Throwing it away
    loses the only evidence that a message reached a mailbox at all when the
    recipient uses Apple Mail with privacy protection on.
    """

    delivered: int
    opens: int
    openers: int
    machine_opens: int
    clicks: int
    clickers: int
    links: list[LinkReport]

    @property
    def open_rate(self) -> float:
        return self.openers / self.delivered if self.delivered else 0.0

    @property
    def click_rate(self) -> float:
        return self.clickers / self.delivered if self.delivered else 0.0

    @property
    def click_to_open(self) -> float:
        """Clickers over openers.

        The only one of the three that is not distorted by privacy prefetching,
        because the inflation it would suffer is in the denominator as well as
        out of it — which is why it is worth reporting beside the other two.
        """
        return self.clickers / self.openers if self.openers else 0.0


def engagement(session: Session, run_id: uuid.UUID) -> Engagement:
    """Counts for one run. One query per figure, all of them indexed.

    `COUNT(DISTINCT send_id)` rather than a flag on `sends`: the event log is
    append-only, so "how many people" is a read-time question and keeping a
    denormalised unique-opener counter would mean a read-modify-write on the
    send row from an endpoint that is hit by every mail proxy in the world.
    """
    sent_states = (SendStatus.SENT, SendStatus.DELIVERED)
    delivered = (
        session.scalar(
            select(func.count())
            .select_from(Send)
            .where(Send.run_id == run_id, Send.status.in_(sent_states))
        )
        or 0
    )

    events = (
        select(TrackingEvent)
        .join(Send, Send.id == TrackingEvent.send_id)
        .where(Send.run_id == run_id)
        .subquery()
    )

    def count(kind: EventKind, *, machine: bool, distinct: bool) -> int:
        column = func.count(func.distinct(events.c.send_id)) if distinct else func.count()
        return (
            session.scalar(
                select(column).where(events.c.kind == kind, events.c.machine.is_(machine))
            )
            or 0
        )

    link_rows = session.execute(
        select(
            TrackedLink.position,
            TrackedLink.url,
            TrackedLink.label,
            func.count().label("clicks"),
            func.count(func.distinct(events.c.send_id)).label("people"),
        )
        .join(events, events.c.link_id == TrackedLink.id)
        .where(events.c.kind == EventKind.CLICK, events.c.machine.is_(False))
        .group_by(TrackedLink.position, TrackedLink.url, TrackedLink.label)
        .order_by(func.count(func.distinct(events.c.send_id)).desc(), TrackedLink.position)
    ).all()

    return Engagement(
        delivered=delivered,
        opens=count(EventKind.OPEN, machine=False, distinct=False),
        openers=count(EventKind.OPEN, machine=False, distinct=True),
        machine_opens=count(EventKind.OPEN, machine=True, distinct=False),
        clicks=count(EventKind.CLICK, machine=False, distinct=False),
        clickers=count(EventKind.CLICK, machine=False, distinct=True),
        links=[
            LinkReport(
                position=row.position,
                url=row.url,
                label=row.label,
                clicks=row.clicks,
                people=row.people,
            )
            for row in link_rows
        ],
    )
