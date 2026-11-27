"""Domain authentication: the records, and whether DNS agrees (M16 FE-1, FE-2).

Before a brand can send, three things have to be true in their DNS and one in
Amazon's. This module generates the first three, checks all four, and says
which of them is wrong in terms a merchant can act on without knowing what a
CNAME is.

**The records are generated, not templated.** DKIM names contain tokens SES
issues per domain, so there is no static copy to paste. SPF has to be *merged*
into an existing record rather than added alongside one — a second `v=spf1`
TXT makes SPF fail outright, which is worse than having none, and is the most
common way this goes wrong. So `records_for` reads what is already published
before deciding what to tell the merchant to add.

**A check reports per record, never one boolean.** "Not verified" sends
somebody to re-read all five records. "The second DKIM CNAME is missing and
the SPF record is proxied" sends them to the two things that are wrong. The
cost is a handful of DNS lookups.

**Cloudflare proxying is detected explicitly**, because it is the failure this
will hit most often and it is invisible to a normal lookup: an orange-clouded
CNAME resolves to Cloudflare's own addresses rather than to `amazonses.com`,
so the record *exists*, the name is right, and DKIM still never verifies. A
checker that only asks "does this name resolve" calls that healthy.

The resolver is given explicit public nameservers rather than the host's. A
developer behind a split-horizon or caching resolver gets different answers
from the one Amazon will get, and the whole point is to predict what Amazon
sees.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from sendox_api.clients import ses
from sendox_api.config import Settings
from sendox_api.models import DomainStatus, SendingDomain

log = structlog.get_logger(__name__)

# Resolvers that answer the way the public internet answers. See the module
# docstring: the host's resolver may not.
PUBLIC_RESOLVERS = ("1.1.1.1", "8.8.8.8")
DNS_TIMEOUT_SECONDS = 5.0

SES_SPF_INCLUDE = "include:amazonses.com"
SPF_PREFIX = "v=spf1"
DMARC_PREFIX = "v=DMARC1"
# Both compared against a lowercased value. DNS TXT content is case-preserving
# and the spec is case-insensitive, so a published "v=DMARC1" must match
# whatever casing the merchant's provider stored it with — the first version
# uppercased the value and compared it to the mixed-case constant, which no
# correct record could ever satisfy, and a live check against a zone that was
# right reported it missing.
SPF_PREFIX_LOWER = SPF_PREFIX.lower()
DMARC_PREFIX_LOWER = DMARC_PREFIX.lower()

# A hostname, loosely. Deliberately permissive about TLDs — a strict list goes
# stale — and strict about the shape, which is what actually catches a typo.
DOMAIN_PATTERN = re.compile(
    r"^(?!-)[a-z0-9-]{1,63}(?<!-)(\.(?!-)[a-z0-9-]{1,63}(?<!-))+$", re.IGNORECASE
)


class InvalidDomain(ValueError):
    """What was typed is not a domain this can authenticate."""


def normalise_domain(value: str) -> str:
    """Strip the things people paste: a scheme, a path, a trailing dot, a www.

    Not cosmetic. `https://www.sendox.online/` is what a merchant copies out of
    their browser, and registering that string with SES produces an identity
    that can never verify and no error that explains why.
    """
    candidate = value.strip().lower()
    candidate = re.sub(r"^[a-z]+://", "", candidate)
    candidate = candidate.split("/")[0].split("?")[0].split("@")[-1]
    candidate = candidate.rstrip(".")
    if candidate.startswith("www."):
        candidate = candidate[4:]
    if not candidate or len(candidate) > 253 or not DOMAIN_PATTERN.match(candidate):
        raise InvalidDomain(f"{value!r} is not a domain name")
    return candidate


# --------------------------------------------------------------- the records


@dataclass(frozen=True, slots=True)
class DnsRecord:
    """One record a merchant has to add, and why."""

    kind: str  # CNAME | TXT
    # Relative to the zone, which is how every DNS dashboard asks for it.
    # "@" means the domain itself.
    name: str
    value: str
    purpose: str
    # Cloudflare and friends must not proxy a record used for authentication.
    must_not_be_proxied: bool = False
    # When an existing record has to be edited rather than a new one added.
    replaces: str | None = None

    def fqdn(self, domain: str) -> str:
        return domain if self.name == "@" else f"{self.name}.{domain}"

    def as_log(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "name": self.name,
            "value": self.value,
            "purpose": self.purpose,
            "must_not_be_proxied": self.must_not_be_proxied,
            "replaces": self.replaces,
        }


def dkim_records(domain: str, tokens: list[str] | tuple[str, ...], zone: str) -> list[DnsRecord]:
    return [
        DnsRecord(
            kind="CNAME",
            name=f"{token}._domainkey",
            value=f"{token}.{zone}",
            purpose=(
                "Lets Amazon sign mail as you. All three are needed — SES rotates between them."
            ),
            must_not_be_proxied=True,
        )
        for token in tokens
    ]


def spf_record(existing: str | None = None) -> DnsRecord:
    """The SPF record to publish, merging into one that already exists.

    Two `v=spf1` TXT records on one name is a permanent error in the SPF
    specification, and the resulting state is *worse* than publishing nothing:
    receivers treat it as a hard failure rather than as no opinion. So when a
    record is already there, this returns an edit of that record rather than a
    second one, and says so in `replaces`.
    """
    if existing and SES_SPF_INCLUDE in existing:
        return DnsRecord(
            kind="TXT",
            name="@",
            value=existing,
            purpose="Already authorises Amazon to send for you. Nothing to change.",
            replaces=existing,
        )
    if existing:
        # Insert before the final `all` mechanism, which must stay last.
        parts = existing.split()
        tail = parts[-1] if parts and parts[-1].endswith("all") else None
        body = parts[:-1] if tail else parts
        merged = " ".join([*body, SES_SPF_INCLUDE, tail or "~all"])
        return DnsRecord(
            kind="TXT",
            name="@",
            value=merged,
            purpose=(
                "Authorises Amazon to send for you. Edit your existing SPF record to "
                "this — do not add a second one, two SPF records fail outright."
            ),
            replaces=existing,
        )
    return DnsRecord(
        kind="TXT",
        name="@",
        value=f"{SPF_PREFIX} {SES_SPF_INCLUDE} ~all",
        purpose="Authorises Amazon to send mail for your domain.",
    )


def dmarc_record(reporting_address: str | None = None, existing: str | None = None) -> DnsRecord:
    """DMARC, starting at `p=none`.

    `none` is monitor-only and that is the correct place to start: a brand
    whose other mail — their helpdesk, their invoicing tool — is not yet
    aligned would have it rejected by `p=quarantine` on day one. The reports
    are what tell them when it is safe to tighten, and this module's job is to
    get them reporting, not to make a policy decision for them.
    """
    if existing and existing.lower().startswith(DMARC_PREFIX_LOWER):
        return DnsRecord(
            kind="TXT",
            name="_dmarc",
            value=existing,
            purpose="A DMARC policy is already published. Left as it is.",
            replaces=existing,
        )
    rua = f" rua=mailto:{reporting_address};" if reporting_address else ""
    return DnsRecord(
        kind="TXT",
        name="_dmarc",
        value=f"{DMARC_PREFIX}; p=none;{rua} fo=1".replace(";;", ";"),
        purpose=(
            "Tells inboxes what to do with mail that fails the checks above, and asks "
            "for reports. `p=none` only monitors — tighten it once the reports are clean."
        ),
    )


def records_for(
    row: SendingDomain, *, reporting_address: str | None = None, live: bool = True
) -> list[DnsRecord]:
    """Everything that has to be in the zone, given what is already there."""
    existing_spf = _published_spf(row.domain) if live else None
    existing_dmarc = _published_dmarc(row.domain) if live else None
    return [
        *dkim_records(row.domain, row.dkim_tokens, row.dkim_hosted_zone),
        spf_record(existing_spf),
        dmarc_record(reporting_address, existing_dmarc),
    ]


# ------------------------------------------------------------- the DNS checks


def _resolver() -> Any:
    import dns.resolver

    resolver = dns.resolver.Resolver(configure=False)
    resolver.nameservers = list(PUBLIC_RESOLVERS)
    resolver.timeout = DNS_TIMEOUT_SECONDS
    resolver.lifetime = DNS_TIMEOUT_SECONDS
    return resolver


def _lookup(name: str, kind: str) -> list[str]:
    """Raw record values, or an empty list. Never raises for "not there"."""
    import dns.resolver

    try:
        answers = _resolver().resolve(name, kind)
    except (
        dns.resolver.NXDOMAIN,
        dns.resolver.NoAnswer,
        dns.resolver.NoNameservers,
        dns.resolver.LifetimeTimeout,
    ):
        return []
    except Exception as exc:  # noqa: BLE001 - a resolver fault is not a verdict
        log.warning("dns.lookup_failed", name=name, kind=kind, error=str(exc))
        return []

    values: list[str] = []
    for answer in answers:
        if kind == "TXT":
            # dnspython splits long TXT strings into chunks exactly as DNS
            # does; joining them back is what the receiving mail server does
            # too, and not doing it truncates every record over 255 bytes.
            values.append("".join(part.decode() for part in answer.strings))
        elif kind == "CNAME":
            values.append(str(answer.target).rstrip("."))
        else:
            # A and AAAA carry an address, not a target. Assuming `.target`
            # for everything crashed the proxy-detection branch — which only
            # runs when a record is misconfigured, so the check blew up
            # precisely when it had something useful to say.
            values.append(str(answer))
    return values


def _published_spf(domain: str) -> str | None:
    for value in _lookup(domain, "TXT"):
        if value.strip().lower().startswith(SPF_PREFIX_LOWER):
            return value.strip()
    return None


def _published_dmarc(domain: str) -> str | None:
    for value in _lookup(f"_dmarc.{domain}", "TXT"):
        if value.strip().lower().startswith(DMARC_PREFIX_LOWER):
            return value.strip()
    return None


@dataclass(frozen=True, slots=True)
class Finding:
    """What DNS says about one expected record."""

    record: DnsRecord
    ok: bool
    found: str | None
    problem: str = ""

    def as_log(self) -> dict[str, Any]:
        return {
            **self.record.as_log(),
            "ok": self.ok,
            "found": self.found,
            "problem": self.problem,
        }


def check_record(domain: str, record: DnsRecord) -> Finding:
    name = record.fqdn(domain)

    if record.kind == "CNAME":
        found = _lookup(name, "CNAME")
        if not found:
            # A proxied CNAME is published as an A record by the proxy, so the
            # CNAME lookup comes back empty while the name plainly resolves.
            # Distinguishing the two is the difference between "you forgot it"
            # and "turn the orange cloud off", and a merchant who is told the
            # first will go and add a record that is already there.
            if _lookup(name, "A"):
                return Finding(
                    record,
                    False,
                    None,
                    "The record exists but is being proxied, so Amazon cannot read it. "
                    "In Cloudflare, set it to “DNS only” (grey cloud).",
                )
            return Finding(record, False, None, "Not found in your DNS yet.")
        actual = found[0].rstrip(".").lower()
        if actual != record.value.rstrip(".").lower():
            return Finding(
                record, False, actual, f"Points at {actual}, but should point at {record.value}."
            )
        return Finding(record, True, actual)

    values = _lookup(name, "TXT")
    if record.name == "@":
        published = _published_spf(domain)
        if published is None:
            return Finding(record, False, None, "No SPF record found on your domain.")
        spf_records = [v for v in values if v.strip().lower().startswith(SPF_PREFIX_LOWER)]
        if len(spf_records) > 1:
            return Finding(
                record,
                False,
                published,
                f"{len(spf_records)} SPF records found. Two is a permanent failure — "
                "merge them into one.",
            )
        if SES_SPF_INCLUDE not in published:
            return Finding(record, False, published, f"Does not include {SES_SPF_INCLUDE}.")
        return Finding(record, True, published)

    published = _published_dmarc(domain)
    if published is None:
        return Finding(record, False, None, "No DMARC record found at _dmarc.")
    return Finding(record, True, published)


# ------------------------------------------------------------- orchestration


def register(
    settings: Settings,
    session: Session,
    tenant_id: uuid.UUID,
    domain: str,
    *,
    created_by: uuid.UUID | None = None,
) -> SendingDomain:
    """Create or adopt the SES identity and store its tokens.

    Adopting rather than failing when the row already exists is deliberate:
    the common reason to call this twice is a merchant who abandoned the
    wizard halfway, and starting them over would reissue DKIM tokens and
    invalidate the records they already added.
    """
    name = normalise_domain(domain)
    row = session.scalars(select(SendingDomain).where(SendingDomain.domain == name)).one_or_none()

    status = ses.create_identity(settings, name)

    if row is None:
        row = SendingDomain(tenant_id=tenant_id, domain=name, created_by=created_by)
        session.add(row)
    _apply(row, status)
    session.flush()
    log.info("sending_domain.registered", tenant=str(tenant_id), domain=name)
    return row


def check(
    settings: Settings,
    session: Session,
    row: SendingDomain,
    *,
    reporting_address: str | None = None,
) -> list[Finding]:
    """Refresh the tokens from SES, check DNS against them, set the status.

    **SES is asked first, and it has to be.** The DKIM record names are built
    from tokens Amazon issues, so checking DNS before refreshing them checks
    whatever tokens the row happened to be holding. For a row that has never
    held any — one restored from a backup, or seeded — that produced a check
    containing no DKIM records at all, which then passed, and reported the
    domain verified without ever having looked at DKIM. Found by running it.

    SES is nonetheless *trusted* last for the verdict. DNS can be correct
    minutes before Amazon notices, so a domain whose records all check out
    but whose identity is still `PENDING` is waiting rather than failing.
    """
    try:
        _apply(row, ses.identity(settings, row.domain))
        row.note = ""
    except ses.SesNotConfigured:
        row.note = "No AWS credentials are configured, so Amazon's side could not be checked."
    except ses.SesRejected as exc:
        row.note = f"Amazon does not know this domain: {exc}"
        row.ses_verified = False
    except ses.SesUnavailable as exc:
        row.note = f"Amazon could not be reached: {exc}"

    findings = [
        check_record(row.domain, record)
        for record in records_for(row, reporting_address=reporting_address)
    ]

    row.dns_findings = [finding.as_log() for finding in findings]
    row.last_checked_at = datetime.now(UTC)

    # No tokens means DKIM was never checked, whatever the other records say.
    # Treating an empty record set as "all passed" is how `all([])` turns a
    # domain nobody has verified into a verified one.
    dns_ok = bool(row.dkim_tokens) and all(finding.ok for finding in findings)
    if not row.dkim_tokens and not row.note:
        row.note = (
            "Amazon has not issued DKIM keys for this domain yet, so there is nothing "
            "to check. Remove it and add it again if this persists."
        )
    if row.ses_verified and dns_ok:
        row.status = DomainStatus.VERIFIED
        row.verified_at = row.verified_at or datetime.now(UTC)
        row.note = ""
    elif row.dkim_status == "FAILED":
        row.status = DomainStatus.FAILED
        row.note = (
            "Amazon stopped checking after 72 hours without finding the DKIM records. "
            "Fix the records below, then remove and re-add the domain to restart it."
        )
    else:
        row.status = DomainStatus.PENDING
        if dns_ok and not row.ses_verified and not row.note:
            row.note = "Your DNS is correct. Amazon usually confirms within an hour."

    session.flush()
    log.info(
        "sending_domain.checked",
        domain=row.domain,
        status=row.status.value,
        dns_ok=dns_ok,
        ses_verified=row.ses_verified,
    )
    return findings


def _apply(row: SendingDomain, status: ses.IdentityStatus) -> None:
    row.ses_verified = status.verified
    row.dkim_status = status.dkim_status
    row.dkim_tokens = list(status.dkim_tokens)
    row.dkim_hosted_zone = status.dkim_hosted_zone


def verified_for(session: Session) -> SendingDomain | None:
    """The domain this workspace may send from, if it has one."""
    return session.scalars(
        select(SendingDomain).where(SendingDomain.status == DomainStatus.VERIFIED).limit(1)
    ).first()
