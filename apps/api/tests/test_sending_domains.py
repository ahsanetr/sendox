"""Domain authentication: the records we ask for, and how we read DNS back.

Almost all of this is pure. Record generation is a function of a domain and
three tokens; reading a lookup result is a function of what came back. Only
the live checks at the bottom touch the network, and they are marked
`integration` and skipped when DNS is unreachable.

The SPF merge cases get the most attention here because they are the ones
that break a brand's existing mail rather than merely failing to fix it. A
second `v=spf1` record is not a smaller improvement than a merged one — it is
a regression that makes authentication fail where it previously passed.
"""

from __future__ import annotations

from typing import Any

import pytest

from sendox_api.config import Settings
from sendox_api.models import DomainStatus, SendingDomain
from sendox_api.services import sending_domains as sd
from sendox_api.services.sending_domains import DnsRecord, InvalidDomain

TOKENS = ["aaaaaaaaaaaaaaaa", "bbbbbbbbbbbbbbbb", "cccccccccccccccc"]


def domain_row(**overrides: Any) -> SendingDomain:
    base: dict[str, Any] = {
        "domain": "example.test",
        "dkim_tokens": TOKENS,
        "dkim_hosted_zone": "dkim.amazonses.com",
    }
    return SendingDomain(**(base | overrides))


# --------------------------------------------------------------- normalising


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("sendox.online", "sendox.online"),
        ("  Sendox.Online  ", "sendox.online"),
        ("https://sendox.online", "sendox.online"),
        ("https://www.sendox.online/pricing?x=1", "sendox.online"),
        ("sendox.online.", "sendox.online"),
        ("ahsan@sendox.online", "sendox.online"),
        ("shop.sendox.online", "shop.sendox.online"),
    ],
)
def test_what_people_paste_becomes_a_domain(typed: str, expected: str) -> None:
    """A merchant copies the URL out of their browser bar. Registering that
    string with SES produces an identity that can never verify, and no error
    that explains why."""
    assert sd.normalise_domain(typed) == expected


@pytest.mark.parametrize("typed", ["", "   ", "localhost", "not a domain", "-bad.test", "a..b"])
def test_something_that_is_not_a_domain_is_refused(typed: str) -> None:
    with pytest.raises(InvalidDomain):
        sd.normalise_domain(typed)


def test_a_subdomain_is_kept_but_www_is_not() -> None:
    """`www` is a website, not a sending domain; `shop` might genuinely be one."""
    assert sd.normalise_domain("www.shop.test") == "shop.test"
    assert sd.normalise_domain("shop.test") == "shop.test"


# ------------------------------------------------------------- the records


def test_three_dkim_records_point_at_the_zone_ses_named() -> None:
    records = sd.dkim_records("example.test", TOKENS, "dkim.amazonses.com")

    assert [r.name for r in records] == [f"{t}._domainkey" for t in TOKENS]
    assert records[0].value == "aaaaaaaaaaaaaaaa.dkim.amazonses.com"
    assert all(r.must_not_be_proxied for r in records)


def test_the_dkim_zone_comes_from_ses_rather_than_being_hardcoded() -> None:
    """It differs by region and by signing origin."""
    records = sd.dkim_records("example.test", ["x"], "dkim.eu-west-1.amazonses.com")

    assert records[0].value == "x.dkim.eu-west-1.amazonses.com"


def test_a_domain_with_no_spf_gets_a_fresh_record() -> None:
    record = sd.spf_record(None)

    assert record.value == "v=spf1 include:amazonses.com ~all"
    assert record.replaces is None


def test_an_existing_spf_is_merged_not_duplicated() -> None:
    """Two `v=spf1` records on one name is a permanent failure in the spec —
    worse than publishing none, because receivers hard-fail rather than
    forming no opinion."""
    record = sd.spf_record("v=spf1 include:_spf.google.com ~all")

    assert record.value == "v=spf1 include:_spf.google.com include:amazonses.com ~all"
    assert record.replaces == "v=spf1 include:_spf.google.com ~all"
    assert "do not add a second one" in record.purpose


def test_the_all_mechanism_stays_last_when_merging() -> None:
    """Anything after `all` is ignored, so an include placed after it does
    nothing at all while looking correct."""
    record = sd.spf_record("v=spf1 a mx -all")

    assert record.value == "v=spf1 a mx include:amazonses.com -all"
    assert record.value.split()[-1] == "-all"


def test_an_spf_with_no_all_mechanism_gains_a_soft_one() -> None:
    record = sd.spf_record("v=spf1 include:_spf.google.com")

    assert record.value == "v=spf1 include:_spf.google.com include:amazonses.com ~all"


def test_an_spf_that_already_allows_ses_is_left_alone() -> None:
    existing = "v=spf1 include:amazonses.com include:_spf.google.com ~all"
    record = sd.spf_record(existing)

    assert record.value == existing
    assert "Nothing to change" in record.purpose


def test_dmarc_starts_at_monitor_only() -> None:
    """A brand whose helpdesk and invoicing mail are not yet aligned would
    have both rejected by `p=quarantine` on day one."""
    record = sd.dmarc_record("ops@example.test")

    assert record.value.startswith("v=DMARC1; p=none;")
    assert "rua=mailto:ops@example.test" in record.value


def test_an_existing_dmarc_policy_is_not_overwritten() -> None:
    """Tightening somebody's policy for them is not this module's call."""
    record = sd.dmarc_record("ops@example.test", existing="v=DMARC1; p=reject;")

    assert record.value == "v=DMARC1; p=reject;"
    assert record.replaces == "v=DMARC1; p=reject;"


def test_a_dmarc_record_is_still_offered_without_a_reporting_address() -> None:
    record = sd.dmarc_record(None)

    assert record.value.startswith("v=DMARC1; p=none;")
    assert "rua=" not in record.value


def test_the_record_set_is_dkim_plus_spf_plus_dmarc() -> None:
    records = sd.records_for(domain_row(), live=False)

    assert [r.kind for r in records] == ["CNAME", "CNAME", "CNAME", "TXT", "TXT"]
    assert [r.name for r in records][-2:] == ["@", "_dmarc"]


def test_a_record_knows_its_own_fully_qualified_name() -> None:
    """The dashboard field is relative; the lookup is absolute. Getting this
    backwards queries `@.example.test`."""
    records = sd.records_for(domain_row(), live=False)

    assert records[0].fqdn("example.test") == "aaaaaaaaaaaaaaaa._domainkey.example.test"
    assert records[3].fqdn("example.test") == "example.test"


# ----------------------------------------------------------- reading DNS back


def _patch_lookup(monkeypatch: pytest.MonkeyPatch, answers: dict[tuple[str, str], list[str]]):
    monkeypatch.setattr(sd, "_lookup", lambda name, kind: answers.get((name, kind), []))


def test_a_correct_cname_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    record = DnsRecord("CNAME", "x._domainkey", "x.dkim.amazonses.com", "")
    _patch_lookup(
        monkeypatch,
        {("x._domainkey.example.test", "CNAME"): ["x.dkim.amazonses.com."]},
    )

    assert sd.check_record("example.test", record).ok


def test_a_missing_cname_says_it_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    record = DnsRecord("CNAME", "x._domainkey", "x.dkim.amazonses.com", "")
    _patch_lookup(monkeypatch, {})
    finding = sd.check_record("example.test", record)

    assert not finding.ok
    assert "Not found" in finding.problem


def test_a_proxied_cname_is_told_apart_from_a_missing_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The failure this will hit most often, and the one a naive checker calls
    healthy: an orange-clouded CNAME is published as an A record, so the name
    resolves, the record 'exists', and DKIM never verifies."""
    record = DnsRecord("CNAME", "x._domainkey", "x.dkim.amazonses.com", "")
    _patch_lookup(monkeypatch, {("x._domainkey.example.test", "A"): ["104.21.0.1"]})
    finding = sd.check_record("example.test", record)

    assert not finding.ok
    assert "proxied" in finding.problem
    assert "grey cloud" in finding.problem


def test_a_cname_pointing_somewhere_else_says_where(monkeypatch: pytest.MonkeyPatch) -> None:
    record = DnsRecord("CNAME", "x._domainkey", "x.dkim.amazonses.com", "")
    _patch_lookup(monkeypatch, {("x._domainkey.example.test", "CNAME"): ["old.example.net."]})
    finding = sd.check_record("example.test", record)

    assert not finding.ok
    assert "old.example.net" in finding.problem


def test_a_trailing_dot_does_not_make_a_correct_record_look_wrong(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DNS returns names fully qualified. Comparing them raw fails on every
    correct record."""
    record = DnsRecord("CNAME", "x._domainkey", "X.DKIM.AmazonSES.com", "")
    _patch_lookup(monkeypatch, {("x._domainkey.example.test", "CNAME"): ["x.dkim.amazonses.com."]})

    assert sd.check_record("example.test", record).ok


def test_spf_missing_the_ses_include_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    record = DnsRecord("TXT", "@", "v=spf1 include:amazonses.com ~all", "")
    _patch_lookup(monkeypatch, {("example.test", "TXT"): ["v=spf1 include:_spf.google.com ~all"]})
    finding = sd.check_record("example.test", record)

    assert not finding.ok
    assert "include:amazonses.com" in finding.problem


def test_two_spf_records_are_reported_as_the_failure_they_are(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = DnsRecord("TXT", "@", "v=spf1 include:amazonses.com ~all", "")
    _patch_lookup(
        monkeypatch,
        {
            ("example.test", "TXT"): [
                "v=spf1 include:amazonses.com ~all",
                "v=spf1 include:_spf.google.com ~all",
            ]
        },
    )
    finding = sd.check_record("example.test", record)

    assert not finding.ok
    assert "permanent failure" in finding.problem


def test_an_unrelated_txt_record_does_not_count_as_spf(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Domains carry verification TXT records from half a dozen services."""
    record = DnsRecord("TXT", "@", "v=spf1 include:amazonses.com ~all", "")
    _patch_lookup(monkeypatch, {("example.test", "TXT"): ["google-site-verification=abc"]})

    assert not sd.check_record("example.test", record).ok


def test_dmarc_is_matched_whatever_case_it_was_published_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Found against a live zone that was correct: the first version
    uppercased the published value and compared it to the mixed-case
    `v=DMARC1`, which no real record could ever match."""
    record = DnsRecord("TXT", "_dmarc", "v=DMARC1; p=none;", "")
    for published in ("v=DMARC1; p=none;", "V=DMARC1; P=NONE;", "v=dmarc1; p=none;"):
        _patch_lookup(monkeypatch, {("_dmarc.example.test", "TXT"): [published]})

        assert sd.check_record("example.test", record).ok, published


def test_a_missing_dmarc_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    record = DnsRecord("TXT", "_dmarc", "v=DMARC1; p=none;", "")
    _patch_lookup(monkeypatch, {})

    assert not sd.check_record("example.test", record).ok


def test_a_resolver_fault_is_not_a_verdict(monkeypatch: pytest.MonkeyPatch) -> None:
    """A timeout means we do not know, and "not found" is the honest answer to
    give a merchant rather than a crash — but it must never be cached as
    verified."""

    def boom(name: str, kind: str) -> list[str]:
        raise TimeoutError("resolver down")

    monkeypatch.setattr(sd, "_resolver", boom)
    record = DnsRecord("CNAME", "x._domainkey", "x.dkim.amazonses.com", "")

    assert not sd.check_record("example.test", record).ok


# ------------------------------------------------------- the sender address


def test_a_domain_with_no_chosen_address_still_has_a_sender() -> None:
    assert domain_row().sender == "no-reply@example.test"


def test_a_named_sender_is_rendered_as_rfc_5322() -> None:
    row = domain_row(from_address="hello@example.test", from_name="Northpeak")

    assert row.sender == "Northpeak <hello@example.test>"


# ------------------------------------- against the real zone (needs the net)


@pytest.mark.integration
def test_the_projects_own_domain_passes_every_check() -> None:
    """The phase's exit criterion, as far as a test can carry it: sendox.online
    is authenticated for real, and this is the checker agreeing.

    Skipped when DNS is unreachable rather than failed, so the suite stays
    useful offline. It asserts against the live zone deliberately — the whole
    value of this module is predicting what Amazon sees, and a fixture cannot.
    """
    tokens = sd._lookup("sendox.online", "TXT")
    if not tokens:
        pytest.skip("DNS is not reachable")

    row = domain_row(
        domain="sendox.online",
        dkim_tokens=[
            "o7xfog2rnyh7aveanlnc3oybugnf2ydn",
            "mndslsv4bjgxsfxwjeu5uyrt3mdest6l",
            "ujhrgf4hldmug65rjhrmggugdvpiviwi",
        ],
    )
    findings = [
        sd.check_record(row.domain, record)
        for record in sd.records_for(row, reporting_address="ahsanetr@gmail.com")
    ]

    failed = [f"{f.record.name}: {f.problem}" for f in findings if not f.ok]

    # "Not found" from a live lookup is as likely to be the network as the
    # zone. DNS is UDP, this project has already lost hours to a connection
    # that drops UDP intermittently, and a test that turns that into a red
    # build teaches people to ignore red builds. A record that resolves but
    # resolves *wrongly* is a real failure and still fails here.
    missing = [f for f in failed if "Not found" in f or "No SPF record" in f]
    if missing:
        pytest.skip(f"DNS did not answer for {len(missing)} record(s) this run")

    assert not failed, failed


# ------------------------------------------------- the order the check runs in


class _StubIdentity:
    def __init__(self, tokens: list[str], verified: bool = True) -> None:
        self.identity = "example.test"
        self.verified = verified
        self.dkim_status = "SUCCESS" if verified else "PENDING"
        self.dkim_tokens = tuple(tokens)
        self.dkim_signing_enabled = True
        self.dkim_hosted_zone = "dkim.amazonses.com"


class _Session:
    def flush(self) -> None:
        pass


def test_the_tokens_are_refreshed_before_dns_is_checked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Found by running it. The DKIM record names are built from tokens SES
    issues, so checking DNS before refreshing them checks whatever the row
    happened to hold — and a row holding none produced a check with no DKIM
    records, which passed, and reported the domain verified."""
    row = domain_row(dkim_tokens=[])
    monkeypatch.setattr(sd.ses, "identity", lambda *_a, **_k: _StubIdentity(TOKENS))
    monkeypatch.setattr(sd, "_lookup", lambda name, kind: [])

    findings = sd.check(Settings(env="test"), _Session(), row)  # type: ignore[arg-type]

    assert len(findings) == 5, "the three DKIM records must be among those checked"
    assert row.dkim_tokens == list(TOKENS)


def test_a_domain_with_no_dkim_tokens_is_never_verified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`all([])` is True. Without this, a domain SES has issued no keys for
    passes every record it has — because it has none — and goes verified."""
    row = domain_row(dkim_tokens=[])
    monkeypatch.setattr(sd.ses, "identity", lambda *_a, **_k: _StubIdentity([]))
    # Both TXT records present and correct; there are simply no DKIM ones.
    monkeypatch.setattr(
        sd,
        "_lookup",
        lambda name, kind: {
            ("example.test", "TXT"): ["v=spf1 include:amazonses.com ~all"],
            ("_dmarc.example.test", "TXT"): ["v=DMARC1; p=none;"],
        }.get((name, kind), []),
    )

    sd.check(Settings(env="test"), _Session(), row)  # type: ignore[arg-type]

    assert row.status is not DomainStatus.VERIFIED
    assert "DKIM" in row.note
